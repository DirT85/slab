"""CPU-only SVG-to-PNG rendering of the shared bubble graph for Telegram."""
from __future__ import annotations

import hashlib
import html
import math
import subprocess

PALETTE = ("#10b981", "#f59e0b", "#ec4899", "#22d3ee", "#a78bfa", "#f97316")


def _position(node: dict, index: int) -> tuple[float, float]:
    if node.get("kind") == "mint":
        return 550, 370
    angle = int.from_bytes(hashlib.sha256(node["id"].encode()).digest()[:4], "big") / 2**32 * math.tau
    kind = node.get("kind")
    ring = 290 if kind == "funder" else 215 if kind == "creator" else 120 + (index % 4) * 46
    return 550 + math.cos(angle) * ring, 370 + math.sin(angle) * ring


def _color(node: dict) -> str:
    if node.get("kind") == "mint":
        return "#8b5cf6"
    if node.get("creation_fee_payer") or node.get("kind") == "creator":
        return "#f59e0b"
    if node.get("cluster"):
        try:
            return PALETTE[(int(node["cluster"].split("-")[-1]) - 1) % len(PALETTE)]
        except ValueError:
            pass
    return "#38bdf8" if node.get("kind") == "funder" else "#3b82f6"


def render_svg(answer: dict) -> str:
    data = answer.get("data") or {}
    nodes = (data.get("nodes") or [])[:65]
    positions = {node["id"]: _position(node, i) for i, node in enumerate(nodes)}
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="760" viewBox="0 0 1100 760">',
           '<rect width="1100" height="760" fill="#080c17"/>',
           '<text x="42" y="48" fill="#e5e7eb" font-size="28" font-family="sans-serif" font-weight="700">SLAB · Token bubble map</text>',
           '<text x="42" y="80" fill="#94a3b8" font-size="15" font-family="sans-serif">Observed holdings and first-SOL funding links · partial coverage is labeled</text>']
    for edge in data.get("edges") or []:
        if edge.get("source") not in positions or edge.get("target") not in positions:
            continue
        x1, y1 = positions[edge["source"]]
        x2, y2 = positions[edge["target"]]
        color = "#2dd4bf" if edge.get("kind") == "funded" else "#f59e0b" if edge.get("kind") == "creation_fee_payer" else "#475569"
        width = 3 if edge.get("kind") == "funded" else 2
        out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-opacity="0.7" stroke-width="{width}"/>')
    for node in nodes:
        x, y = positions[node["id"]]
        radius = max(8, min(33, float(node.get("size") or 10)))
        label = html.escape(str(node.get("label") or node["id"][:8])[:16])
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" fill="{_color(node)}" stroke="#e2e8f0" stroke-opacity="0.6" stroke-width="2"/>')
        out.append(f'<text x="{x:.1f}" y="{y-radius-8:.1f}" text-anchor="middle" fill="#e2e8f0" font-size="13" font-family="sans-serif">{label}</text>')
    summary = html.escape(str(answer.get("summary") or "Map coverage unavailable")[:100])
    coverage = html.escape(str(answer.get("coverage") or "")[:145])
    out += [f'<text x="42" y="690" fill="#e5e7eb" font-size="18" font-family="sans-serif">{summary}</text>',
            f'<text x="42" y="720" fill="#94a3b8" font-size="14" font-family="sans-serif">{coverage}</text>',
            '</svg>']
    return "".join(out)


def render_png(answer: dict) -> bytes:
    """Use the system's librsvg renderer; no Python image package or GPU needed."""
    svg = render_svg(answer).encode()
    try:
        result = subprocess.run(["rsvg-convert", "--format", "png"], input=svg,
                                capture_output=True, timeout=15, check=True)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("CPU SVG renderer unavailable") from None
    if not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("SVG renderer did not produce PNG")
    return result.stdout
