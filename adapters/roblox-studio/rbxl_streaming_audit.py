#!/usr/bin/env python3
"""
Generalized streaming low-RAM Roblox binary place (.rbxl) audit & baseline-manifest tool
for the TRIAD Orchestration Roblox Studio adapter.

Why streaming Python + cached JSON manifests instead of two-file Lune deserialization:
- Deserializing two 80+ MB .rbxl files in one Lune process can spike RAM to 3-5 GB on 16 GB hosts.
- This CLI streams chunks sequentially in 2 passes (Pass A: lightweight tree + Name; Pass B:
  filtered part/script/attribute/SmoothGrid properties only for audited subtrees), keeping peak
  RAM ~4x-7x lower and never holding two .rbxl files in memory simultaneously.
- Immutable backup baselines can be cached once into compact JSON manifests (< 30 KB), so Pass 2
  only parses the single active .rbxl file.

Dependencies:
- Python 3.10+ stdlib for uncompressed .rbxl chunks (used in CI unit tests).
- `lz4` (`lz4.block`) and `zstandard` (or Python 3.14+ stdlib `compression.zstd`) for compressed
  Studio-saved .rbxl files.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import struct
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


RBXL_MAGIC = b"<roblox!\x89\xff\x0d\x0a\x1a\x0a"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"

BASEPART_CLASSES = frozenset({
    "Part", "WedgePart", "CornerWedgePart", "TrussPart",
    "MeshPart", "UnionOperation", "NegateOperation", "IntersectOperation",
    "SpawnLocation", "Seat", "VehicleSeat", "FlagStand", "SkateboardPlatform",
})
SCRIPT_CLASSES = frozenset({"Script", "LocalScript", "ModuleScript"})

_NORMALS = (
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
    (-1.0, 0.0, 0.0),
    (0.0, -1.0, 0.0),
    (0.0, 0.0, -1.0),
)


def _build_orient_table() -> dict[int, tuple[float, ...]]:
    table: dict[int, tuple[float, ...]] = {}
    for oid in range(36):
        rx, ry, rz = _NORMALS[oid // 6]
        ux, uy, uz = _NORMALS[oid % 6]
        bx = ry * uz - rz * uy
        by = rz * ux - rx * uz
        bz = rx * uy - ry * ux
        if abs(bx) + abs(by) + abs(bz) > 0.5:
            # Roblox binary CFrame orient_id is 1-indexed (0 = full 9-float matrix; 1..36 = axis-aligned IDs; 2 = identity)
            table[oid + 1] = (rx, ux, bx, ry, uy, by, rz, uz, bz)
    return table


_ORIENT_TABLE = _build_orient_table()


def _decompress_chunk(raw: bytes, clen: int, ulen: int) -> bytes:
    if clen == 0:
        return raw
    if raw[:4] == ZSTD_MAGIC:
        try:
            import zstandard
            return zstandard.ZstdDecompressor().decompress(raw, max_output_size=ulen)
        except ImportError:
            try:
                from compression import zstd as stdlib_zstd
                return stdlib_zstd.decompress(raw)
            except ImportError as exc:
                raise RuntimeError("Zstd-compressed .rbxl chunk requires 'zstandard' (or Python 3.14+).") from exc
    try:
        import lz4.block
        return lz4.block.decompress(raw, uncompressed_size=ulen)
    except ImportError as exc:
        raise RuntimeError("LZ4-compressed .rbxl chunk requires the 'lz4' package (`pip install lz4`).") from exc


def _read_interleaved_u32(buf: bytes | memoryview, offset: int, count: int) -> list[int]:
    b0 = buf[offset : offset + count]
    b1 = buf[offset + count : offset + 2 * count]
    b2 = buf[offset + 2 * count : offset + 3 * count]
    b3 = buf[offset + 3 * count : offset + 4 * count]
    return [(b0[i] << 24) | (b1[i] << 16) | (b2[i] << 8) | b3[i] for i in range(count)]


def _read_interleaved_i32(buf: bytes | memoryview, offset: int, count: int) -> list[int]:
    u = _read_interleaved_u32(buf, offset, count)
    return [(v >> 1) ^ -(v & 1) for v in u]


def _read_referents(buf: bytes | memoryview, offset: int, count: int) -> list[int]:
    deltas = _read_interleaved_i32(buf, offset, count)
    out: list[int] = []
    acc = 0
    for d in deltas:
        acc += d
        out.append(acc)
    return out


def _read_interleaved_f32(buf: bytes | memoryview, offset: int, count: int) -> list[float]:
    u = _read_interleaved_u32(buf, offset, count)
    rot = [((v >> 1) | ((v & 1) << 31)) for v in u]
    packed = struct.pack(f"<{count}I", *rot)
    return list(struct.unpack(f"<{count}f", packed))


def _parse_string_attributes(blob: bytes) -> dict[str, str]:
    if not blob or len(blob) < 4:
        return {}
    out: dict[str, str] = {}
    pos = 0
    n_bytes = len(blob)
    count = struct.unpack_from("<I", blob, pos)[0]
    pos += 4
    for _ in range(count):
        if pos + 4 > n_bytes:
            break
        nlen = struct.unpack_from("<I", blob, pos)[0]
        pos += 4
        if pos + nlen + 1 > n_bytes:
            break
        key = blob[pos : pos + nlen].decode("utf-8", "replace")
        pos += nlen
        tid = blob[pos]
        pos += 1
        if tid == 0x02:
            if pos + 4 > n_bytes:
                break
            vlen = struct.unpack_from("<I", blob, pos)[0]
            pos += 4
            out[key] = blob[pos : pos + vlen].decode("utf-8", "replace")
            pos += vlen
        elif tid == 0x03:
            pos += 1
        elif tid in (0x05, 0x0E):
            pos += 4
        elif tid in (0x06, 0x09, 0x10, 0x18):
            pos += 8
        elif tid in (0x0F, 0x11):
            pos += 12
        elif tid in (0x0A, 0x19):
            pos += 16
        elif tid == 0x14:
            pos += 12
            if pos >= n_bytes:
                break
            orient = blob[pos]
            pos += 1
            if orient == 0:
                pos += 36
        elif tid == 0x17:
            if pos + 4 > n_bytes:
                break
            kcnt = struct.unpack_from("<I", blob, pos)[0]
            pos += 4 + kcnt * 12
        elif tid == 0x1A:
            if pos + 4 > n_bytes:
                break
            kcnt = struct.unpack_from("<I", blob, pos)[0]
            pos += 4 + kcnt * 20
        else:
            break
    return out


def scan_smoothgrid_slots(sg: bytes, tracked_slots: tuple[int, ...]) -> tuple[int, dict[int, int]]:
    """
    O(1)-RAM streaming scan of Roblox Terrain.SmoothGrid 32x32x32 RLE chunks.
    Handles shoreline cells (run byte == 0 -> trailing water byte, count == 1).
    """
    n = len(sg)
    slot_set = set(tracked_slots)
    hist = {s: 0 for s in tracked_slots}
    if n < 2:
        return 0, hist

    i = 2
    chunk_count = 0
    while i + 12 <= n:
        i += 12
        chunk_count += 1
        t = 0
        while t < 32768:
            b = sg[i]
            i += 1
            mat = b & 63
            if b & 64:
                i += 1  # occupancy byte
            if b & 128:
                rb = sg[i]
                i += 1
                if rb == 0:
                    i += 1  # shoreline water byte
                    c = 1
                else:
                    c = rb + 1
            else:
                c = 1
            if mat in slot_set:
                hist[mat] += c
            t += c
        if t != 32768:
            raise ValueError(f"SmoothGrid desync at chunk #{chunk_count}: t={t}, offset={i}/{n}")
    return chunk_count, hist


def _file_sha256(path: Path) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while True:
            blk = f.read(1 << 20)
            if not blk:
                break
            size += len(blk)
            h.update(blk)
    return size, h.hexdigest()


def parse_subtree_specs(raw: str) -> dict[str, tuple[str, ...]]:
    """Parse 'Label=Service.Path.Subtree,Label2=Workspace.Foo' into a path map."""
    out: dict[str, tuple[str, ...]] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        if "=" in entry:
            label, dotpath = entry.split("=", 1)
            out[label.strip()] = tuple(p.strip() for p in dotpath.split(".") if p.strip())
        else:
            segs = tuple(p.strip() for p in entry.split(".") if p.strip())
            if segs:
                out[segs[-1]] = segs
    return out


def extract_manifest(
    rbxl_path: Path,
    *,
    protected_subtrees: dict[str, tuple[str, ...]] | None = None,
    archive_prefix: str = "Archive_",
    archive_attr: str = "ArchivedFrom",
    tracked_terrain_slots: tuple[int, ...] = (42, 43, 44, 45),
    skip_smoothgrid: bool = False,
) -> dict[str, Any]:
    """Stream one .rbxl file in two lightweight passes and emit a compact JSON-ready manifest."""
    t0 = time.perf_counter()
    size_bytes, sha256_hex = _file_sha256(rbxl_path)
    subtrees_spec = protected_subtrees or {}

    def _iter_chunks():
        with rbxl_path.open("rb") as f:
            magic = f.read(16)
            if magic[:14] != RBXL_MAGIC:
                raise ValueError(f"Not a binary Roblox .rbxl file: {rbxl_path}")
            _hdr = f.read(16)
            while True:
                ch = f.read(16)
                if len(ch) < 16:
                    break
                ctype = ch[:4]
                clen, ulen, _ = struct.unpack("<III", ch[4:16])
                if ctype == b"END\x00":
                    break
                raw = f.read(clen if clen > 0 else ulen)
                yield ctype, clen, ulen, raw

    # Pass A: tree + names only (skips huge SmoothGrid payloads)
    classes: dict[int, tuple[str, list[int]]] = {}
    inst_cls: dict[int, str] = {}
    names: dict[int, str] = {}
    parents: dict[int, int] = {}
    children_map: dict[int, list[int]] = defaultdict(list)

    for ctype, clen, ulen, raw in _iter_chunks():
        if ctype not in (b"INST", b"PROP", b"PRNT"):
            del raw
            continue
        if ctype == b"PROP" and ulen > 25_000_000:
            del raw
            continue
        data = _decompress_chunk(raw, clen, ulen)
        del raw
        pos = 0
        if ctype == b"INST":
            cid = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            slen = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            cname = data[pos : pos + slen].decode("utf-8", "replace")
            pos += slen + 1
            cnt = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            refs = _read_referents(data, pos, cnt)
            classes[cid] = (cname, refs)
            for r in refs:
                inst_cls[r] = cname
        elif ctype == b"PRNT":
            cnt = struct.unpack_from("<I", data, 1)[0]
            ch_refs = _read_referents(data, 5, cnt)
            pa_refs = _read_referents(data, 5 + cnt * 4, cnt)
            for c_ref, p_ref in zip(ch_refs, pa_refs):
                parents[c_ref] = p_ref
                children_map[p_ref].append(c_ref)
        elif ctype == b"PROP":
            cid = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            slen = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            pname = data[pos : pos + slen].decode("utf-8", "replace")
            pos += slen
            ptype = data[pos]
            pos += 1
            _cname, refs = classes[cid]
            if pname == "Name" and ptype == 0x01:
                for r in refs:
                    l = struct.unpack_from("<I", data, pos)[0]
                    pos += 4
                    names[r] = data[pos : pos + l].decode("utf-8", "replace")
                    pos += l
        del data

    root_services: dict[str, int] = {}
    for ref in children_map.get(-1, []):
        root_services[inst_cls.get(ref, names.get(ref, ""))] = ref
        root_services[names.get(ref, "")] = ref

    def find_path(segs: tuple[str, ...]) -> int | None:
        if not segs:
            return None
        cur = root_services.get(segs[0])
        if cur is None:
            return None
        for seg in segs[1:]:
            nxt = next((c for c in children_map.get(cur, []) if names.get(c) == seg), None)
            if nxt is None:
                return None
            cur = nxt
        return cur

    def get_descendants(node: int | None) -> list[int]:
        if node is None:
            return []
        out: list[int] = []
        stack = list(children_map.get(node, []))
        while stack:
            cur = stack.pop()
            out.append(cur)
            ch = children_map.get(cur)
            if ch:
                stack.extend(ch)
        return out

    def full_path(ref: int) -> str:
        parts: list[str] = []
        cur = ref
        seen = 0
        while cur != -1 and cur in inst_cls and seen < 64:
            parts.append(names.get(cur, inst_cls[cur]))
            cur = parents.get(cur, -1)
            seen += 1
        parts.reverse()
        return ".".join(parts)

    ws = root_services.get("Workspace")
    ws_desc_set = set(get_descendants(ws))

    keep_part_refs: set[int] = set()
    keep_attr_refs: set[int] = set()
    for segs in subtrees_spec.values():
        node = find_path(segs)
        if node is not None:
            keep_part_refs.update(get_descendants(node))

    archive_nodes: dict[str, int] = {}
    if archive_prefix:
        for svc_name in ("ServerStorage", "ReplicatedStorage"):
            svc = root_services.get(svc_name)
            if svc is None:
                continue
            for r in get_descendants(svc):
                nm = names.get(r, "")
                if nm.startswith(archive_prefix) and inst_cls.get(r) in ("Folder", "Model") and nm not in archive_nodes:
                    archive_nodes[nm] = r
                    keep_attr_refs.update(children_map.get(r, []))
                    keep_part_refs.update(get_descendants(r))

    # Pass B: filtered part properties, scripts, archive attributes, and O(1)-RAM SmoothGrid scan
    cframes: dict[int, tuple[tuple[float, float, float], tuple[float, ...]]] = {}
    sizes: dict[int, tuple[float, float, float]] = {}
    colors: dict[int, tuple[int, int, int]] = {}
    materials: dict[int, int] = {}
    mat_variants: dict[int, str] = {}
    anchored: dict[int, bool] = {}
    can_collide: dict[int, bool] = {}
    transparencies: dict[int, float] = {}
    shapes: dict[int, int] = {}
    attr_blobs: dict[int, bytes] = {}
    script_hashes: dict[int, str] = {}

    unanchored_total = 0
    unanchored_ws = 0
    mirrored_cframes_ws = 0
    mirrored_cframe_samples: list[str] = []
    sg_bytes = 0
    sg_chunks = 0
    sg_slots: dict[int, int] = {s: 0 for s in tracked_terrain_slots}

    for ctype, clen, ulen, raw in _iter_chunks():
        if ctype != b"PROP":
            del raw
            continue
        if skip_smoothgrid and ulen > 25_000_000:
            del raw
            continue
        data = _decompress_chunk(raw, clen, ulen)
        del raw
        pos = 0
        cid = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        slen = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        pname = data[pos : pos + slen].decode("utf-8", "replace")
        pos += slen
        ptype = data[pos]
        pos += 1
        cname, refs = classes[cid]
        n = len(refs)

        if pname == "Source" and ptype == 0x01 and cname in SCRIPT_CLASSES:
            for r in refs:
                l = struct.unpack_from("<I", data, pos)[0]
                pos += 4
                src = data[pos : pos + l]
                pos += l
                h = hashlib.sha256()
                h.update(cname.encode("utf-8"))
                h.update(b"|")
                h.update(src)
                script_hashes[r] = h.hexdigest()

        elif pname == "AttributesSerialize" and ptype == 0x01:
            for r in refs:
                l = struct.unpack_from("<I", data, pos)[0]
                pos += 4
                if l > 0 and r in keep_attr_refs:
                    attr_blobs[r] = bytes(data[pos : pos + l])
                pos += l

        elif pname == "SmoothGrid" and ptype == 0x01 and cname == "Terrain":
            l = struct.unpack_from("<I", data, pos)[0]
            sg_bytes = l
            if not skip_smoothgrid and l > 0:
                sg_chunks, sg_slots = scan_smoothgrid_slots(data[pos + 4 : pos + 4 + l], tracked_terrain_slots)

        elif cname in BASEPART_CLASSES:
            if pname == "Anchored" and ptype == 0x02:
                for i, r in enumerate(refs):
                    val = bool(data[pos + i])
                    if not val:
                        unanchored_total += 1
                        if r in ws_desc_set:
                            unanchored_ws += 1
                    if r in keep_part_refs:
                        anchored[r] = val
            elif pname == "CanCollide" and ptype == 0x02:
                for i, r in enumerate(refs):
                    if r in keep_part_refs:
                        can_collide[r] = bool(data[pos + i])
            elif pname == "CFrame" and ptype == 0x10:
                rots: list[tuple[float, ...] | None] = [None] * n
                for i, r in enumerate(refs):
                    oid = data[pos]
                    pos += 1
                    if oid == 0:
                        m = struct.unpack_from("<9f", data, pos)
                        pos += 36
                        if r in ws_desc_set:
                            det = (
                                m[0] * (m[4] * m[8] - m[5] * m[7])
                                - m[1] * (m[3] * m[8] - m[5] * m[6])
                                + m[2] * (m[3] * m[7] - m[4] * m[6])
                            )
                            if (not math.isfinite(det)) or det < 0.0:
                                mirrored_cframes_ws += 1
                                if len(mirrored_cframe_samples) < 10:
                                    mirrored_cframe_samples.append(full_path(r))
                        if r in keep_part_refs:
                            rots[i] = m
                    elif r in keep_part_refs:
                        rots[i] = _ORIENT_TABLE.get(oid, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0))
                xs = _read_interleaved_f32(data, pos, n)
                ys = _read_interleaved_f32(data, pos + n * 4, n)
                zs = _read_interleaved_f32(data, pos + n * 8, n)
                for i, r in enumerate(refs):
                    if r in keep_part_refs:
                        cframes[r] = ((xs[i], ys[i], zs[i]), rots[i] or (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0))
            elif pname == "size" and ptype == 0x0E:
                xs = _read_interleaved_f32(data, pos, n)
                ys = _read_interleaved_f32(data, pos + n * 4, n)
                zs = _read_interleaved_f32(data, pos + n * 8, n)
                for i, r in enumerate(refs):
                    if r in keep_part_refs:
                        sizes[r] = (xs[i], ys[i], zs[i])
            elif pname == "Color3uint8" and ptype == 0x1A:
                g_off = pos + n
                b_off = pos + 2 * n
                for i, r in enumerate(refs):
                    if r in keep_part_refs:
                        colors[r] = (data[pos + i], data[g_off + i], data[b_off + i])
            elif pname == "Material" and ptype == 0x12:
                for r, v in zip(refs, _read_interleaved_u32(data, pos, n)):
                    if r in keep_part_refs:
                        materials[r] = v
            elif pname == "MaterialVariantSerialized" and ptype == 0x01:
                for r in refs:
                    l = struct.unpack_from("<I", data, pos)[0]
                    pos += 4
                    if l > 0 and r in keep_part_refs:
                        mat_variants[r] = data[pos : pos + l].decode("utf-8", "replace")
                    pos += l
            elif pname == "Transparency" and ptype == 0x04:
                for r, v in zip(refs, _read_interleaved_f32(data, pos, n)):
                    if r in keep_part_refs:
                        transparencies[r] = v
            elif pname == "shape" and ptype == 0x12:
                for r, v in zip(refs, _read_interleaved_u32(data, pos, n)):
                    if r in keep_part_refs:
                        shapes[r] = v
        del data

    def subtree_fingerprint(node: int | None) -> dict[str, Any]:
        if node is None:
            return {"missing": True, "descendants": -1, "direct_children": -1}
        desc = get_descendants(node)
        direct = len(children_map.get(node, []))
        geom_recs: list[str] = []
        full_recs: list[str] = []
        part_count = 0
        for r in desc:
            cls = inst_cls.get(r, "")
            nm = names.get(r, "")
            if cls in BASEPART_CLASSES:
                part_count += 1
                cf = cframes.get(r)
                if cf:
                    (px, py, pz), rot = cf
                    p_str = f"{round(px, 3):.3f},{round(py, 3):.3f},{round(pz, 3):.3f}"
                    r_str = ",".join(f"{round(v, 4):.4f}" for v in rot)
                else:
                    p_str, r_str = "0,0,0", "id"
                sz = sizes.get(r, (0.0, 0.0, 0.0))
                s_str = f"{round(sz[0], 3):.3f},{round(sz[1], 3):.3f},{round(sz[2], 3):.3f}"
                g_rec = f"{cls}|{nm}|{p_str}|{r_str}|{s_str}|{int(anchored.get(r, False))}|{int(can_collide.get(r, True))}|{shapes.get(r, 1)}"
                geom_recs.append(g_rec)
                col = colors.get(r, (163, 162, 165))
                hex_c = f"#{col[0]:02X}{col[1]:02X}{col[2]:02X}"
                full_recs.append(f"{g_rec}|{hex_c}|{materials.get(r, 256)}|{mat_variants.get(r, '')}|{round(transparencies.get(r, 0.0), 3):.3f}")
            else:
                g_rec = f"{cls}|{nm}"
                geom_recs.append(g_rec)
                full_recs.append(g_rec)
        geom_recs.sort()
        full_recs.sort()
        return {
            "missing": False,
            "descendants": len(desc),
            "direct_children": direct,
            "part_count": part_count,
            "geometry_fp": hashlib.sha256("\n".join(geom_recs).encode("utf-8")).hexdigest()[:24],
            "full_fp": hashlib.sha256("\n".join(full_recs).encode("utf-8")).hexdigest()[:24],
        }

    protected_out = {k: subtree_fingerprint(find_path(segs)) for k, segs in subtrees_spec.items()}

    archives_out: dict[str, dict[str, Any]] = {}
    for nm, node in sorted(archive_nodes.items()):
        roots = children_map.get(node, [])
        with_attr = sum(
            1 for rr in roots
            if _parse_string_attributes(attr_blobs.get(rr, b"")).get(archive_attr, "").strip()
        )
        fp = subtree_fingerprint(node)
        archives_out[nm] = {
            "roots": len(roots),
            "descendants": fp["descendants"],
            "with_archive_attr": with_attr,
            "missing_archive_attr": len(roots) - with_attr,
            "full_fp": fp["full_fp"],
        }

    scripts_out: dict[str, str] = {}
    for svc_name in (
        "Workspace", "ReplicatedStorage", "ServerScriptService",
        "ServerStorage", "StarterPlayer", "StarterGui", "StarterPack",
    ):
        for r in get_descendants(root_services.get(svc_name)):
            if r in script_hashes:
                scripts_out[full_path(r)] = script_hashes[r]

    ws_top = sorted(names.get(c, inst_cls.get(c, "")) for c in (children_map.get(ws, []) if ws is not None else []))
    manifest = {
        "schema_version": 1,
        "parse_seconds": round(time.perf_counter() - t0, 3),
        "file": {"path": str(rbxl_path), "name": rbxl_path.name, "size_bytes": size_bytes, "sha256": sha256_hex},
        "workspace_top": {"count": len(ws_top), "names": ws_top},
        "unanchored": {"workspace": unanchored_ws, "total": unanchored_total},
        "mirrored_cframes": {"workspace": mirrored_cframes_ws, "samples": mirrored_cframe_samples},
        "protected_subtrees": protected_out,
        "archives": archives_out,
        "scripts": {"count": len(scripts_out), "sha256_by_path": dict(sorted(scripts_out.items()))},
        "smoothgrid": {
            "scanned": not skip_smoothgrid,
            "bytes": sg_bytes,
            "chunks": sg_chunks,
            "tracked_slots": {str(k): sg_slots[k] for k in sorted(sg_slots)},
        },
    }
    del classes, inst_cls, names, parents, children_map, cframes, sizes, colors
    gc.collect()
    return manifest


def compare_manifests(
    cur: dict[str, Any],
    base: dict[str, Any] | None,
    *,
    allow_color_only: set[str] | None = None,
) -> dict[str, Any]:
    allow = allow_color_only or set()
    p0: list[str] = []
    p1: list[str] = []

    mir_ws = cur.get("mirrored_cframes", {}).get("workspace", 0)
    if mir_ws > 0:
        samples = cur.get("mirrored_cframes", {}).get("samples", [])
        sample_str = f" (e.g. {', '.join(samples[:3])})" if samples else ""
        p0.append(f"{mir_ws} Workspace BaseParts have mirrored/non-finite CFrames (det < 0 or NaN){sample_str}")

    prot: dict[str, dict[str, Any]] = {}
    for k, c in cur["protected_subtrees"].items():
        if base is None or k not in base["protected_subtrees"]:
            prot[k] = {"status": "NO_BASELINE", **c}
            continue
        b = base["protected_subtrees"][k]
        if c["full_fp"] == b["full_fp"]:
            st = "IDENTICAL"
        elif c["geometry_fp"] == b["geometry_fp"] and c["descendants"] == b["descendants"] and c["direct_children"] == b["direct_children"]:
            if k in allow:
                st = "COLOR_ONLY_PERMITTED"
            else:
                st = "COLOR_ONLY_UNAUTHORIZED"
                p1.append(f"Protected subtree '{k}' has unauthorized color/material change (0 geometry drift)")
        else:
            st = "GEOMETRY_DRIFT"
            p0.append(f"Protected subtree '{k}' geometry/count drift")
        prot[k] = {"status": st, "descendants": c["descendants"], "direct_children": c["direct_children"]}

    prior_ok = 0
    prior_tot = 0
    for nm, c in cur["archives"].items():
        if base and nm in base["archives"]:
            prior_tot += 1
            if c["full_fp"] == base["archives"][nm]["full_fp"]:
                prior_ok += 1
            else:
                p0.append(f"Prior archive '{nm}' modified")
        elif c["missing_archive_attr"] > 0:
            p1.append(f"New archive '{nm}' missing archive attribution on {c['missing_archive_attr']}/{c['roots']} roots")

    if base:
        for nm in base["archives"]:
            if nm not in cur["archives"]:
                p0.append(f"Prior archive '{nm}' deleted")

        b_sc = base["scripts"]["sha256_by_path"]
        c_sc = cur["scripts"]["sha256_by_path"]
        changed_scripts = [k for k in sorted(set(b_sc) | set(c_sc)) if b_sc.get(k) != c_sc.get(k)]
        if changed_scripts:
            p0.append(f"{len(changed_scripts)} scripts changed vs baseline")

        unanch_delta = cur["unanchored"]["total"] - base["unanchored"]["total"]
        if unanch_delta > 0:
            p1.append(f"{unanch_delta} newly unanchored parts introduced")

        if cur["smoothgrid"]["scanned"] and base["smoothgrid"].get("scanned"):
            for s_key, c_cnt in cur["smoothgrid"]["tracked_slots"].items():
                b_cnt = base["smoothgrid"]["tracked_slots"].get(s_key, 0)
                if c_cnt < b_cnt:
                    p0.append(f"Terrain slot {s_key} dropped from {b_cnt} to {c_cnt}")
    else:
        changed_scripts = []
        unanch_delta = 0

    verdict = "FAIL" if (p0 or p1) else "PASS"
    return {
        "verdict": verdict,
        "p0_issues": p0,
        "p1_issues": p1,
        "protected_subtrees": prot,
        "archives_prior_identical": f"{prior_ok}/{prior_tot}",
        "scripts_changed": changed_scripts,
        "unanchored_delta": unanch_delta,
        "mirrored_cframes_workspace": mir_ws,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TRIAD streaming low-RAM Roblox .rbxl audit CLI.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name in ("manifest", "audit"):
        sp = sub.add_parser(name)
        sp.add_argument("rbxl", type=Path)
        sp.add_argument("--protected-subtrees", type=str, default="", help="Label=Service.A.B,Label2=Workspace.C")
        sp.add_argument("--archive-prefix", type=str, default="Archive_")
        sp.add_argument("--archive-attr", type=str, default="ArchivedFrom")
        sp.add_argument("--terrain-slots", type=str, default="42,43,44,45")
        sp.add_argument("--skip-smoothgrid", action="store_true")
        if name == "manifest":
            sp.add_argument("--out", type=Path, required=True)
        else:
            sp.add_argument("--baseline", type=Path, default=None, help="Cached .json manifest or sequential .rbxl")
            sp.add_argument("--allow-color-only", type=str, default="")
            sp.add_argument("--json-out", type=Path, default=None)

    args = ap.parse_args(argv)
    subtrees = parse_subtree_specs(args.protected_subtrees)
    slots = tuple(int(x.strip()) for x in args.terrain_slots.split(",") if x.strip())

    cur = extract_manifest(
        args.rbxl,
        protected_subtrees=subtrees,
        archive_prefix=args.archive_prefix,
        archive_attr=args.archive_attr,
        tracked_terrain_slots=slots,
        skip_smoothgrid=args.skip_smoothgrid,
    )

    if args.cmd == "manifest":
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        print(f"MANIFEST_WRITTEN {args.out} ({args.out.stat().st_size:,} B) in {cur['parse_seconds']:.2f}s")
        return 0

    base = None
    if args.baseline is not None:
        if args.baseline.suffix.lower() == ".json":
            base = json.loads(args.baseline.read_text(encoding="utf-8"))
        else:
            base = extract_manifest(
                args.baseline,
                protected_subtrees=subtrees,
                archive_prefix=args.archive_prefix,
                archive_attr=args.archive_attr,
                tracked_terrain_slots=slots,
                skip_smoothgrid=args.skip_smoothgrid,
            )
    allow = {s.strip() for s in args.allow_color_only.split(",") if s.strip()}
    rep = compare_manifests(cur, base, allow_color_only=allow)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps({"current": cur, "report": rep}, indent=2), encoding="utf-8")
    print(json.dumps(rep, indent=2))
    return 0 if rep["verdict"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
