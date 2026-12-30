from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree

DEFAULT_MAX_CHUNK_CHARS = 6000


@dataclass
class Chunk:
    chunk_id: str
    source_type: str
    unit_kind: str
    source_ref: str
    location: Dict[str, Any]
    text: str
    raw_text: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "source_type": self.source_type,
            "unit_kind": self.unit_kind,
            "source_ref": self.source_ref,
            "location": self.location,
            "text": self.text,
            "raw_text": self.raw_text,
            "metadata": self.metadata,
        }


def _make_chunk_id(source_type: str, source_ref: str, index: int, raw_text: str = "") -> str:
    content_hash = hashlib.sha256((raw_text or "").encode("utf-8")).hexdigest()[:16]
    digest = hashlib.sha256(f"{source_type}|{source_ref}|{index}|{content_hash}".encode("utf-8")).hexdigest()[:12]
    return f"chk_{source_type}_{digest}"


def split_chunk_in_half(chunk: Chunk, min_chars: int = 800) -> Optional[Tuple[Chunk, Chunk]]:
    """Split a chunk's raw_text into two smaller chunks on a line boundary."""
    raw = (chunk.raw_text or "").strip()
    if len(raw) <= min_chars:
        return None

    mid = len(raw) // 2
    split_pos = raw.rfind("\n", 0, mid + 200)
    if split_pos < len(raw) // 4:
        split_pos = raw.find("\n", mid)
    if split_pos == -1 or split_pos <= 0 or split_pos >= len(raw) - 1:
        split_pos = raw.rfind(" ", 0, mid + 100)
    if split_pos <= 0 or split_pos >= len(raw) - 1:
        split_pos = mid

    left_raw = raw[:split_pos].strip()
    right_raw = raw[split_pos:].strip()
    if not left_raw or not right_raw:
        return None

    header = chunk.text[: chunk.text.find(chunk.raw_text)].rstrip() if chunk.raw_text in chunk.text else ""
    parts: List[Chunk] = []
    for idx, part_raw in enumerate((left_raw, right_raw), start=1):
        part_ref = f"{chunk.source_ref}#split{idx}"
        part_text = f"{header}\n\n{part_raw}" if header else part_raw
        parts.append(
            Chunk(
                chunk_id=_make_chunk_id(chunk.source_type, part_ref, idx, part_raw),
                source_type=chunk.source_type,
                unit_kind=chunk.unit_kind,
                source_ref=part_ref,
                location=dict(chunk.location),
                text=part_text,
                raw_text=part_raw,
                metadata={**chunk.metadata, "split_part": idx, "parent_chunk_id": chunk.chunk_id},
            )
        )
    return parts[0], parts[1]


def _local_name(element: Any) -> str:
    tag = getattr(element, "tag", "")
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _clean_whitespace(text: str) -> str:
    normalized = re.sub(r"\r\n?", "\n", text or "")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in normalized.splitlines()]
    return "\n".join(line for line in lines if line).strip()


DOCLANG_SKIP_TAGS = {"location", "layer", "page_header", "page_footer", "marker"}
DOCLANG_TABLE_CELL_TAGS = {"fcel", "ched", "rhed", "lcel", "ecel", "ucel"}


def _element_text(element: Any) -> str:
    parts: List[str] = []

    def collect(node: Any) -> None:
        tag = _local_name(node).lower()
        if tag in DOCLANG_SKIP_TAGS:
            return
        if node.text:
            parts.append(node.text)
        for child in node:
            collect(child)
            if child.tail:
                parts.append(child.tail)

    collect(element)
    return _clean_whitespace(" ".join(parts))


def _parse_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    match = re.search(r"\d+", str(value))
    if not match:
        return None
    parsed = int(match.group(0))
    return parsed if parsed >= 1 else None


def _extract_page_from_attrs(element: Any) -> Optional[int]:
    for attr_name in ("page", "page_no", "page_num", "n_page"):
        val = element.get(attr_name)
        if val is not None:
            parsed = _parse_int(val)
            if parsed is not None:
                return parsed
    coords = element.get("coords")
    if coords:
        first_part = coords.split(",", 1)[0]
        parsed = _parse_int(first_part)
        if parsed is not None:
            return parsed
    return None


def _empty_location() -> Dict[str, Any]:
    return {
        "file": None,
        "symbol": None,
        "section": None,
        "page": None,
        "line_start": None,
        "line_end": None,
        "table": None,
        "figure": None,
    }


def _split_long_blocks(blocks: List[str], max_chars: int) -> List[str]:
    if not blocks:
        return []
    groups: List[str] = []
    current: List[str] = []
    current_len = 0

    for block in blocks:
        text = block.strip()
        if not text:
            continue
        if len(text) > max_chars:
            if current:
                groups.append("\n\n".join(current))
                current = []
                current_len = 0
            for start in range(0, len(text), max_chars):
                part = text[start : start + max_chars].strip()
                if part:
                    groups.append(part)
            continue

        added = len(text) + (2 if current else 0)
        if current and current_len + added > max_chars:
            groups.append("\n\n".join(current))
            current = [text]
            current_len = len(text)
        else:
            current.append(text)
            current_len += added

    if current:
        groups.append("\n\n".join(current))
    return groups


def _parse_xml(xml_content: str) -> etree._Element:
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    return etree.fromstring(xml_content.encode("utf-8"), parser=parser)


def _format_table_element(element: Any) -> str:
    rows: List[str] = []
    has_otsl = any(_local_name(el).lower() in DOCLANG_TABLE_CELL_TAGS | {"nl"} for el in element.iter())
    if has_otsl:
        current_row: List[str] = []
        for child in element.iter():
            name = _local_name(child).lower()
            if name == "nl":
                if any(current_row):
                    rows.append(" | ".join(current_row))
                current_row = []
            elif name in DOCLANG_TABLE_CELL_TAGS:
                current_row.append(_element_text(child))
        if any(current_row):
            rows.append(" | ".join(current_row))
        if rows:
            return "\n".join(rows)

    for child in element.iter():
        name = _local_name(child).lower()
        if name in {"row", "tr"}:
            cells = [
                _element_text(cell)
                for cell in child
                if _local_name(cell).lower() in {"cell", "td", "th", "entry"}
            ]
            if any(cells):
                rows.append(" | ".join(cells))
    if rows:
        return "\n".join(rows)
    return _element_text(element)


def _build_paper_chunks_from_blocks(
    items: List[Dict[str, Any]],
    max_chars: int,
) -> List[Chunk]:
    """Build paper chunks, packing small consecutive items up to max_chars."""
    expanded: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        groups = _split_long_blocks(item["blocks"], max_chars)
        for part_idx, group_text in enumerate(groups):
            base_ref = item["source_ref"]
            source_ref = base_ref if len(groups) == 1 else f"{base_ref}#part{part_idx + 1}"
            location = _empty_location()
            location.update(item["location"])
            expanded.append({
                "unit_kind": item["unit_kind"],
                "origin_parser": item["origin_parser"],
                "source_ref": source_ref,
                "location": location,
                "text": group_text,
                "part": part_idx + 1,
                "total_parts": len(groups),
            })

    if not expanded:
        return []

    batches: List[List[Dict[str, Any]]] = []
    current_batch: List[Dict[str, Any]] = []
    current_len = 0

    for entry in expanded:
        entry_len = len(entry["text"])
        # Keep large tables isolated; pack smaller consecutive items up to max_chars.
        is_large_table = entry["unit_kind"] == "table" and entry_len > max_chars // 2
        if is_large_table:
            if current_batch:
                batches.append(current_batch)
                current_batch = []
                current_len = 0
            batches.append([entry])
            continue

        marker_overhead = 80
        added = entry_len + marker_overhead + (2 if current_batch else 0)
        if current_batch and (
            current_len + added > max_chars
            or current_batch[0]["origin_parser"] != entry["origin_parser"]
        ):
            batches.append(current_batch)
            current_batch = [entry]
            current_len = entry_len + marker_overhead
        else:
            current_batch.append(entry)
            current_len += added

    if current_batch:
        batches.append(current_batch)

    kind_priority = {
        "abstract": 0,
        "table": 1,
        "section": 2,
        "figure": 3,
        "formula": 4,
        "footnote": 5,
        "front_matter": 6,
    }

    chunks: List[Chunk] = []
    for idx, batch in enumerate(batches):
        if len(batch) == 1:
            entry = batch[0]
            location = entry["location"]
            header_parts = [f"Source parser: {entry['origin_parser']}"]
            if location.get("section"):
                header_parts.append(f"Section: {location['section']}")
            if location.get("page") is not None:
                header_parts.append(f"Page: {location['page']}")
            if location.get("table"):
                header_parts.append(f"Table: {location['table']}")
            if location.get("figure"):
                header_parts.append(f"Figure: {location['figure']}")
            header = "\n".join(header_parts)
            raw_text = entry["text"]
            source_ref = entry["source_ref"]
            chunks.append(
                Chunk(
                    chunk_id=_make_chunk_id("paper", source_ref, idx, raw_text),
                    source_type="paper",
                    unit_kind=entry["unit_kind"],
                    source_ref=source_ref,
                    location=location,
                    text=f"{header}\n\n{raw_text}",
                    raw_text=raw_text,
                    metadata={
                        "origin_parser": entry["origin_parser"],
                        "part": entry["part"],
                        "total_parts": entry["total_parts"],
                    },
                )
            )
            continue

        primary = min(batch, key=lambda e: kind_priority.get(e["unit_kind"], 99))
        location = dict(primary["location"])
        sections = []
        for e in batch:
            sec = e["location"].get("section")
            if sec and sec not in sections:
                sections.append(sec)
        rendered_parts: List[str] = []
        for e in batch:
            loc = e["location"]
            tag_parts = [e["unit_kind"]]
            if loc.get("section"):
                tag_parts.append(loc["section"])
            if loc.get("page") is not None:
                tag_parts.append(f"p.{loc['page']}")
            if loc.get("table"):
                tag_parts.append(str(loc["table"]))
            if loc.get("figure"):
                tag_parts.append(str(loc["figure"]))
            rendered_parts.append(f"[{' | '.join(tag_parts)}]\n{e['text']}")

        raw_text = "\n\n".join(rendered_parts)
        source_ref = f"{batch[0]['source_ref']}..+{len(batch)-1}"
        header_parts = [f"Source parser: {primary['origin_parser']}"]
        if sections:
            header_parts.append(f"Sections: {' ; '.join(sections[:4])}")
        if location.get("page") is not None:
            header_parts.append(f"Page: {location['page']}")
        header = "\n".join(header_parts)
        chunks.append(
            Chunk(
                chunk_id=_make_chunk_id("paper", source_ref, idx, raw_text),
                source_type="paper",
                unit_kind=primary["unit_kind"],
                source_ref=source_ref,
                location=location,
                text=f"{header}\n\n{raw_text}",
                raw_text=raw_text,
                metadata={
                    "origin_parser": primary["origin_parser"],
                    "packed_count": len(batch),
                },
            )
        )
    return chunks


def _extract_grobid_items(xml_content: str, source_file: str) -> List[Dict[str, Any]]:
    root = _parse_xml(xml_content)
    items: List[Dict[str, Any]] = []

    title_el = next((el for el in root.iter() if _local_name(el) == "title" and el.get("type") == "main"), None)
    if title_el is not None:
        title_text = _element_text(title_el)
        if title_text:
            items.append({
                "unit_kind": "front_matter",
                "origin_parser": "grobid",
                "source_ref": f"{source_file}::front_matter::title",
                "location": {"section": "Title", "page": _extract_page_from_attrs(title_el) or 1},
                "blocks": [title_text],
            })

    for abstract_el in (el for el in root.iter() if _local_name(el) == "abstract"):
        text = _element_text(abstract_el)
        if text:
            items.append({
                "unit_kind": "abstract",
                "origin_parser": "grobid",
                "source_ref": f"{source_file}::abstract",
                "location": {"section": "Abstract", "page": _extract_page_from_attrs(abstract_el) or 1},
                "blocks": [text],
            })

    body_el = next((el for el in root.iter() if _local_name(el) == "body"), None)
    if body_el is not None:
        def walk_div(div_el: Any, section_path: List[str], counter: List[int]) -> None:
            head_el = next((c for c in div_el if _local_name(c) == "head"), None)
            heading = _element_text(head_el) if head_el is not None else ""
            if head_el is not None and head_el.get("n"):
                heading = f"{head_el.get('n')} {heading}".strip()
            current_path = section_path + ([heading] if heading else [])
            section_label = " > ".join(current_path) if current_path else "Body"
            page = _extract_page_from_attrs(div_el)
            if page is None and head_el is not None:
                page = _extract_page_from_attrs(head_el)

            para_blocks: List[str] = []
            for child in div_el:
                tag = _local_name(child)
                if tag == "head":
                    continue
                if tag == "div":
                    if para_blocks:
                        counter[0] += 1
                        items.append({
                            "unit_kind": "section",
                            "origin_parser": "grobid",
                            "source_ref": f"{source_file}::section::{counter[0]}::{section_label}",
                            "location": {"section": section_label, "page": page},
                            "blocks": para_blocks,
                        })
                        para_blocks = []
                    walk_div(child, current_path, counter)
                elif tag == "p":
                    text = _element_text(child)
                    if text:
                        para_blocks.append(text)
                        if page is None:
                            page = _extract_page_from_attrs(child)
                elif tag == "formula":
                    text = _element_text(child)
                    if text:
                        counter[0] += 1
                        items.append({
                            "unit_kind": "formula",
                            "origin_parser": "grobid",
                            "source_ref": f"{source_file}::formula::{counter[0]}",
                            "location": {"section": section_label, "page": _extract_page_from_attrs(child) or page},
                            "blocks": [text],
                        })
                elif tag == "figure":
                    fig_type = (child.get("type") or "").lower()
                    head = next((c for c in child if _local_name(c) == "head"), None)
                    label = next((c for c in child if _local_name(c) == "label"), None)
                    fig_desc = next((c for c in child if _local_name(c) == "figDesc"), None)
                    fig_label = _element_text(label) if label is not None else ""
                    if not fig_label and head is not None:
                        fig_label = _element_text(head)
                    fig_page = _extract_page_from_attrs(child) or page
                    if fig_type == "table":
                        table_el = next((c for c in child if _local_name(c) == "table"), None)
                        blocks = []
                        if head is not None:
                            blocks.append(_element_text(head))
                        if fig_desc is not None:
                            blocks.append(_element_text(fig_desc))
                        if table_el is not None:
                            blocks.append(_format_table_element(table_el))
                        counter[0] += 1
                        items.append({
                            "unit_kind": "table",
                            "origin_parser": "grobid",
                            "source_ref": f"{source_file}::table::{fig_label or counter[0]}",
                            "location": {
                                "section": section_label,
                                "page": fig_page,
                                "table": fig_label or f"Table {counter[0]}",
                            },
                            "blocks": [b for b in blocks if b],
                        })
                    else:
                        blocks = []
                        if head is not None:
                            blocks.append(_element_text(head))
                        if fig_desc is not None:
                            blocks.append(_element_text(fig_desc))
                        if blocks:
                            counter[0] += 1
                            items.append({
                                "unit_kind": "figure",
                                "origin_parser": "grobid",
                                "source_ref": f"{source_file}::figure::{fig_label or counter[0]}",
                                "location": {
                                    "section": section_label,
                                    "page": fig_page,
                                    "figure": fig_label or f"Figure {counter[0]}",
                                },
                                "blocks": [b for b in blocks if b],
                            })

            if para_blocks:
                counter[0] += 1
                items.append({
                    "unit_kind": "section",
                    "origin_parser": "grobid",
                    "source_ref": f"{source_file}::section::{counter[0]}::{section_label}",
                    "location": {"section": section_label, "page": page},
                    "blocks": para_blocks,
                })

        counter = [0]
        top_divs = [c for c in body_el if _local_name(c) == "div"]
        if top_divs:
            for div in top_divs:
                walk_div(div, [], counter)
        else:
            walk_div(body_el, [], counter)

    back_el = next((el for el in root.iter() if _local_name(el) == "back"), None)
    if back_el is not None:
        note_blocks = [
            _element_text(el)
            for el in back_el.iter()
            if _local_name(el) == "note" and _element_text(el)
        ]
        if note_blocks:
            items.append({
                "unit_kind": "footnote",
                "origin_parser": "grobid",
                "source_ref": f"{source_file}::footnotes",
                "location": {"section": "Footnotes", "page": _extract_page_from_attrs(back_el)},
                "blocks": note_blocks,
            })

    return items


def _extract_docling_items(xml_content: str, source_file: str) -> List[Dict[str, Any]]:
    root = _parse_xml(xml_content)
    items: List[Dict[str, Any]] = []
    section_stack: List[str] = []
    current_page: int = 1
    current_blocks: List[str] = []
    counter = 0

    def current_section() -> str:
        return " > ".join(section_stack) if section_stack else "Document"

    def flush_section() -> None:
        nonlocal counter, current_blocks
        if not current_blocks:
            return
        counter += 1
        label = current_section()
        unit_kind = "abstract" if "abstract" in label.lower() else "section"
        items.append({
            "unit_kind": unit_kind,
            "origin_parser": "docling",
            "source_ref": f"{source_file}::{unit_kind}::{counter}::{label}",
            "location": {"section": label, "page": current_page},
            "blocks": current_blocks,
        })
        current_blocks = []

    def walk(node: Any) -> None:
        nonlocal counter, current_page
        tag = _local_name(node).lower()
        if tag in DOCLANG_SKIP_TAGS:
            return
        if tag == "page_break":
            flush_section()
            current_page += 1
            return

        page_attr = _extract_page_from_attrs(node)
        if page_attr is not None:
            current_page = page_attr

        if tag in {"section_header", "heading", "title", "h1", "h2", "h3", "h4"}:
            text = _element_text(node)
            if text:
                flush_section()
                level = _parse_int(node.get("level"))
                if level is None and tag.startswith("h") and len(tag) == 2 and tag[1].isdigit():
                    level = int(tag[1])
                if level is None:
                    level = 1
                while len(section_stack) >= level:
                    section_stack.pop()
                section_stack.append(text)
            return

        if tag in {"table", "table_item"}:
            flush_section()
            counter += 1
            table_label = node.get("label") or node.get("id") or f"Table {counter}"
            caption_el = next((c for c in node.iter() if _local_name(c).lower() == "caption"), None)
            blocks = []
            if caption_el is not None:
                cap = _element_text(caption_el)
                if cap:
                    blocks.append(cap)
            table_text = _format_table_element(node)
            if table_text:
                blocks.append(table_text)
            if blocks:
                items.append({
                    "unit_kind": "table",
                    "origin_parser": "docling",
                    "source_ref": f"{source_file}::table::{table_label}",
                    "location": {
                        "section": current_section(),
                        "page": page_attr or current_page,
                        "table": str(table_label),
                    },
                    "blocks": blocks,
                })
            return

        if tag in {"figure", "picture", "image"}:
            flush_section()
            counter += 1
            fig_label = node.get("label") or node.get("id") or f"Figure {counter}"
            caption_el = next((c for c in node.iter() if _local_name(c).lower() == "caption"), None)
            blocks = []
            if caption_el is not None:
                cap = _element_text(caption_el)
                if cap:
                    blocks.append(cap)
            if not blocks:
                raw = _element_text(node)
                if raw:
                    meaningful_tokens = [tok for tok in raw.split() if len(tok) > 1 or tok.isdigit()]
                    compact = " ".join(meaningful_tokens)
                    if compact:
                        blocks.append(compact[:1200])
            if blocks:
                items.append({
                    "unit_kind": "figure",
                    "origin_parser": "docling",
                    "source_ref": f"{source_file}::figure::{fig_label}",
                    "location": {
                        "section": current_section(),
                        "page": page_attr or current_page,
                        "figure": str(fig_label),
                    },
                    "blocks": blocks,
                })
            return

        if tag in {"formula", "equation"}:
            text = _element_text(node)
            if text:
                flush_section()
                counter += 1
                items.append({
                    "unit_kind": "formula",
                    "origin_parser": "docling",
                    "source_ref": f"{source_file}::formula::{counter}",
                    "location": {
                        "section": current_section(),
                        "page": page_attr or current_page,
                    },
                    "blocks": [text],
                })
            return

        if tag in {"footnote"}:
            text = _element_text(node)
            if text:
                flush_section()
                counter += 1
                items.append({
                    "unit_kind": "footnote",
                    "origin_parser": "docling",
                    "source_ref": f"{source_file}::footnote::{counter}",
                    "location": {
                        "section": current_section(),
                        "page": page_attr or current_page,
                    },
                    "blocks": [text],
                })
            return

        if tag in {"paragraph", "text", "list_item", "ldiv", "p", "code", "caption"}:
            text = _element_text(node)
            if text:
                current_blocks.append(text)
            return

        for child in node:
            walk(child)

    walk(root)
    flush_section()
    return items


def _token_set(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))


def _extract_urls(text: str) -> set[str]:
    return {
        url.rstrip(".,;:)")
        for url in re.findall(r"https?://[^\s<>\"']+", (text or "").lower())
    }


def _deduplicate_paper_items(
    docling_items: List[Dict[str, Any]],
    grobid_items: List[Dict[str, Any]],
    overlap_threshold: float = 0.65,
) -> List[Dict[str, Any]]:
    if not docling_items:
        return grobid_items
    if not grobid_items:
        return docling_items

    docling_full_text = " ".join(block for item in docling_items for block in item["blocks"])
    docling_corpus_tokens = _token_set(docling_full_text)
    docling_urls = _extract_urls(docling_full_text)
    docling_has_abstract = any(item["unit_kind"] == "abstract" for item in docling_items)

    merged = list(docling_items)
    for item in grobid_items:
        kind = item["unit_kind"]
        if kind == "front_matter":
            merged.append(item)
            continue
        if kind == "formula":
            merged.append(item)
            continue

        item_text = " ".join(item["blocks"])
        item_urls = _extract_urls(item_text)
        has_new_url = bool(item_urls - docling_urls)

        if kind == "abstract" and docling_has_abstract and not has_new_url:
            continue

        if has_new_url:
            merged.append(item)
            continue

        tokens = _token_set(item_text)
        if not tokens:
            continue
        containment = len(tokens & docling_corpus_tokens) / len(tokens)
        if containment >= overlap_threshold:
            continue
        merged.append(item)

    return merged


def chunk_paper_inputs(
    docling_xml: Optional[str] = None,
    grobid_xml: Optional[str] = None,
    docling_source_file: str = "docling.xml",
    grobid_source_file: str = "grobid.tei.xml",
    max_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    deduplicate_sources: bool = True,
) -> List[Chunk]:
    docling_items: List[Dict[str, Any]] = []
    grobid_items: List[Dict[str, Any]] = []
    if docling_xml and docling_xml.strip():
        docling_items = _extract_docling_items(docling_xml, docling_source_file)
    if grobid_xml and grobid_xml.strip():
        grobid_items = _extract_grobid_items(grobid_xml, grobid_source_file)

    if deduplicate_sources and docling_items and grobid_items:
        items = _deduplicate_paper_items(docling_items, grobid_items)
    else:
        items = docling_items + grobid_items
    return _build_paper_chunks_from_blocks(items, max_chars=max_chars)


def _record_line_bounds(record: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    loc = record.get("location") or {}
    return loc.get("start_line"), loc.get("end_line")


def _format_record(category: str, record: Dict[str, Any]) -> str:
    loc = record.get("location") or {}
    line_start = loc.get("start_line")
    prefix = f"L{line_start}: " if line_start is not None else ""

    if category == "imports":
        if record.get("import_type") == "import":
            names = ", ".join(
                f"{n['module']} as {n['alias']}" if n.get("alias") else n["module"]
                for n in record.get("names", [])
            )
            return f"{prefix}import {names}"
        module = record.get("module") or ""
        dots = "." * (record.get("level") or 0)
        names = ", ".join(
            f"{n['name']} as {n['alias']}" if n.get("alias") else n["name"]
            for n in record.get("names", [])
        )
        return f"{prefix}from {dots}{module} import {names}"

    if category == "classes":
        bases = ", ".join(b for b in record.get("bases", []) if b)
        doc = record.get("docstring")
        line = f"{prefix}class {record.get('name')}({bases})"
        if doc:
            line += f' """{doc[:300]}"""'
        return line

    if category == "functions":
        params = ", ".join(
            f"{p['name']}"
            + (f": {p['annotation']}" if p.get("annotation") else "")
            + (f" = {p['default']}" if p.get("default") is not None else "")
            for p in record.get("parameters", [])
        )
        async_prefix = "async " if record.get("is_async") else ""
        ret = f" -> {record['return_annotation']}" if record.get("return_annotation") else ""
        line = f"{prefix}{async_prefix}def {record.get('name')}({params}){ret}"
        doc = record.get("docstring")
        if doc:
            line += f' """{doc[:300]}"""'
        return line

    if category == "assignments":
        a_type = record.get("assignment_type")
        if a_type == "assignment":
            targets = " = ".join(t for t in record.get("targets", []) if t)
            return f"{prefix}{targets} = {record.get('value')}"
        if a_type == "annotated_assignment":
            ann = f": {record.get('annotation')}" if record.get("annotation") else ""
            val = f" = {record.get('value')}" if record.get("value") is not None else ""
            return f"{prefix}{record.get('target')}{ann}{val}"
        if a_type == "augmented_assignment":
            return f"{prefix}{record.get('target')} [{record.get('operator')}] {record.get('value')}"
        return f"{prefix}{record.get('target')} := {record.get('value')}"

    if category == "function_calls":
        pos = [a for a in record.get("positional_arguments", []) if a is not None]
        kw = [
            f"{k['name']}={k['value']}" if k.get("name") else f"**{k['value']}"
            for k in record.get("keyword_arguments", [])
        ]
        args = ", ".join(pos + kw)
        return f"{prefix}call {record.get('callable')}({args})"

    if category == "numerical_literals":
        return f"{prefix}num {record.get('value')} ({record.get('value_type')})"

    if category == "assertions":
        return f"{prefix}assert {record.get('test')}"

    if category == "decorators":
        return f"{prefix}@{record.get('decorated_type')} {record.get('decorated_name')}"

    if category == "control_structures":
        stype = record.get("structure_type")
        if stype in {"if", "while"}:
            return f"{prefix}{stype} {record.get('test')}"
        if stype in {"for", "async_for"}:
            return f"{prefix}{stype} {record.get('target')} in {record.get('iterable')}"
        if stype in {"with", "async_with"}:
            return f"{prefix}{stype} {', '.join(record.get('items', []))}"
        return f"{prefix}{stype}"

    return f"{prefix}{json.dumps(record, ensure_ascii=False)}"


def _config_unit_kind(relative_path: str, file_type: str) -> str:
    lower_path = relative_path.lower()
    lower_name = lower_path.rsplit("/", 1)[-1]
    if file_type == "md" or lower_name.startswith("readme"):
        return "readme"
    if lower_name in {"requirements.txt", "pyproject.toml", "setup.cfg", "environment.yml", "environment.yaml"}:
        return "dependency_file"
    if file_type == "sh":
        return "script"
    return "config"


def _group_scope_records(
    extracted_data: Dict[str, Any],
) -> Dict[Tuple[str, ...], List[Tuple[str, Dict[str, Any]]]]:
    groups: Dict[Tuple[str, ...], List[Tuple[str, Dict[str, Any]]]] = {}
    selected_categories = (
        "imports",
        "classes",
        "functions",
        "assignments",
        "function_calls",
        "numerical_literals",
        "assertions",
        "control_structures",
    )
    lines_with_expr: Dict[Tuple[str, ...], set] = {}
    for category in ("assignments", "function_calls"):
        for record in extracted_data.get(category) or []:
            scope = tuple(record.get("scope") or [])
            line_no = (record.get("location") or {}).get("start_line")
            if line_no is not None:
                lines_with_expr.setdefault(scope, set()).add(line_no)

    for category in selected_categories:
        for record in extracted_data.get(category) or []:
            scope = tuple(record.get("scope") or [])
            if category == "numerical_literals":
                line_no = (record.get("location") or {}).get("start_line")
                if line_no is not None and line_no in lines_with_expr.get(scope, set()):
                    continue
            if category in {"classes", "functions"} and record.get("name"):
                owner_scope = scope + (record["name"],)
            else:
                owner_scope = scope
            groups.setdefault(owner_scope, []).append((category, record))

    for records in groups.values():
        records.sort(key=lambda item: ((item[1].get("location") or {}).get("start_line") or 0, item[0]))
    return groups


def chunk_git_json(
    git_data: Dict[str, Any],
    max_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    pack_small_scopes: bool = True,
) -> List[Chunk]:
    chunks: List[Chunk] = []
    commit_hash = (git_data.get("repository_metadata") or {}).get("commit_hash")

    for file_entry in git_data.get("files") or []:
        if not file_entry.get("extraction_successfully"):
            continue
        rel_path = file_entry.get("relative_path") or "unknown.py"
        extracted_data = file_entry.get("extracted_data") or {}
        scope_groups = _group_scope_records(extracted_data)
        module_doc = file_entry.get("docstring")

        if not scope_groups and module_doc:
            scope_groups[()] = []

        scope_blocks: List[Dict[str, Any]] = []
        for scope_tuple in sorted(scope_groups.keys()):
            items = scope_groups[scope_tuple]
            lines: List[str] = []
            line_starts: List[int] = []
            line_ends: List[int] = []

            if not scope_tuple and module_doc:
                lines.append(f'module_docstring: """{module_doc[:500]}"""')

            for category, record in items:
                lines.append(_format_record(category, record))
                ls, le = _record_line_bounds(record)
                if ls is not None:
                    line_starts.append(ls)
                if le is not None:
                    line_ends.append(le)

            if not lines:
                continue

            unit_kind = "file"
            symbol: Optional[str] = ".".join(scope_tuple) if scope_tuple else None
            if any(cat == "classes" and rec.get("name") == (scope_tuple[-1] if scope_tuple else None) for cat, rec in items):
                unit_kind = "class"
            elif any(cat == "functions" and rec.get("name") == (scope_tuple[-1] if scope_tuple else None) for cat, rec in items):
                unit_kind = "function"

            body_text = "\n".join(lines)
            scope_blocks.append({
                "unit_kind": unit_kind,
                "symbol": symbol,
                "line_start": min(line_starts) if line_starts else 1,
                "line_end": max(line_ends) if line_ends else (min(line_starts) if line_starts else 1),
                "lines": lines,
                "text": body_text,
            })

        if not scope_blocks:
            continue

        batches: List[List[Dict[str, Any]]] = []
        if pack_small_scopes:
            current_batch: List[Dict[str, Any]] = []
            current_len = 0
            for block in scope_blocks:
                block_text = f"[{block['unit_kind']}: {block['symbol'] or '<module>'}]\n{block['text']}"
                block_len = len(block_text)
                if current_batch and current_len + block_len + 2 > max_chars:
                    batches.append(current_batch)
                    current_batch = [block]
                    current_len = block_len
                else:
                    current_batch.append(block)
                    current_len += block_len + (2 if len(current_batch) > 1 else 0)
            if current_batch:
                batches.append(current_batch)
        else:
            batches = [[block] for block in scope_blocks]

        for batch_idx, batch in enumerate(batches):
            if len(batch) == 1:
                block = batch[0]
                unit_kind = block["unit_kind"]
                symbol = block["symbol"]
                parts = _split_long_blocks(block["lines"], max_chars)
                for part_idx, body_text in enumerate(parts):
                    base_ref = f"{rel_path}::{symbol}" if symbol else rel_path
                    source_ref = base_ref if len(parts) == 1 else f"{base_ref}#part{part_idx + 1}"
                    location = _empty_location()
                    location["file"] = rel_path
                    location["symbol"] = symbol
                    location["line_start"] = block["line_start"]
                    location["line_end"] = block["line_end"]
                    header = (
                        f"File: {rel_path}\n"
                        f"Kind: {unit_kind}\n"
                        f"Symbol: {symbol or '<module>'}\n"
                        f"Lines: {location['line_start']}-{location['line_end']}"
                    )
                    chunks.append(
                        Chunk(
                            chunk_id=_make_chunk_id("code", source_ref, batch_idx * 100 + part_idx, body_text),
                            source_type="code",
                            unit_kind=unit_kind,
                            source_ref=source_ref,
                            location=location,
                            text=f"{header}\n\n{body_text}",
                            raw_text=body_text,
                            metadata={
                                "commit_hash": commit_hash,
                                "module_name": file_entry.get("module_name"),
                                "part": part_idx + 1,
                                "total_parts": len(parts),
                            },
                        )
                    )
            else:
                has_class = any(b["unit_kind"] == "class" for b in batch)
                has_func = any(b["unit_kind"] == "function" for b in batch)
                unit_kind = "class" if has_class else ("function" if has_func else "file")
                symbols = [b["symbol"] for b in batch if b["symbol"]]
                line_start = min(b["line_start"] for b in batch)
                line_end = max(b["line_end"] for b in batch)
                rendered = "\n\n".join(
                    f"[{b['unit_kind']}: {b['symbol'] or '<module>'}]\n{b['text']}"
                    for b in batch
                )
                source_ref = f"{rel_path}#chunk{batch_idx + 1}"
                location = _empty_location()
                location["file"] = rel_path
                location["symbol"] = symbols[0] if len(symbols) == 1 else None
                location["line_start"] = line_start
                location["line_end"] = line_end
                header = (
                    f"File: {rel_path}\n"
                    f"Kind: {unit_kind}\n"
                    f"Symbols: {', '.join(symbols) if symbols else '<module>'}\n"
                    f"Lines: {line_start}-{line_end}"
                )
                chunks.append(
                    Chunk(
                        chunk_id=_make_chunk_id("code", source_ref, batch_idx, rendered),
                        source_type="code",
                        unit_kind=unit_kind,
                        source_ref=source_ref,
                        location=location,
                        text=f"{header}\n\n{rendered}",
                        raw_text=rendered,
                        metadata={
                            "commit_hash": commit_hash,
                            "module_name": file_entry.get("module_name"),
                            "symbols": symbols,
                            "part": batch_idx + 1,
                            "total_parts": len(batches),
                        },
                    )
                )

    for cfg_entry in git_data.get("config_files") or []:
        if not cfg_entry.get("extraction_successfully"):
            continue
        rel_path = cfg_entry.get("relative_path") or "unknown_config"
        file_type = (cfg_entry.get("file_type") or "").lower()
        unit_kind = _config_unit_kind(rel_path, file_type)
        extracted = cfg_entry.get("extracted_data") or {}
        serialized = json.dumps(extracted, indent=2, ensure_ascii=False, default=str)
        groups = _split_long_blocks(serialized.splitlines(), max_chars)
        for part_idx, body_text in enumerate(groups):
            source_ref = rel_path if len(groups) == 1 else f"{rel_path}#part{part_idx + 1}"
            location = _empty_location()
            location["file"] = rel_path
            location["line_start"] = 1
            header = (
                f"File: {rel_path}\n"
                f"Kind: {unit_kind}\n"
                f"FileType: {file_type}"
            )
            chunks.append(
                Chunk(
                    chunk_id=_make_chunk_id("code", source_ref, part_idx, body_text),
                    source_type="code",
                    unit_kind=unit_kind,
                    source_ref=source_ref,
                    location=location,
                    text=f"{header}\n\n{body_text}",
                    raw_text=body_text,
                    metadata={
                        "commit_hash": commit_hash,
                        "file_type": file_type,
                        "is_config": True,
                        "part": part_idx + 1,
                        "total_parts": len(groups),
                    },
                )
            )

    return chunks
