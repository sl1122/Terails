from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from ...config import DATA_DIR, load_config


KNOWLEDGE_FILE = Path(__file__).resolve().parent / "knowledge_cards.json"
REFLECTION_INDEX_FILE = DATA_DIR / "reflection_index.json"
MEMORY_STORE_FILE = DATA_DIR / "provenance_memory.json"


@dataclass
class EvidenceRef:
    source_type: str  # knowledge_card | reflection_doc | anti_pattern | data_checkup | run_memory
    source_id: str
    title: str
    excerpt: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GroundedStep:
    order: int
    title: str
    arcgis_pro_path: str
    qgis_path: str
    checks: list[str]
    needs_confirmation: list[str]
    evidence_refs: list[EvidenceRef]

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "title": self.title,
            "arcgis_pro_path": self.arcgis_pro_path,
            "qgis_path": self.qgis_path,
            "checks": self.checks,
            "needs_confirmation": self.needs_confirmation,
            "evidence_refs": [e.to_dict() for e in self.evidence_refs],
        }


@dataclass
class GroundedAnalysisReport:
    query: str
    matched_categories: list[str]
    anti_pattern_alerts: list[dict[str, Any]]
    recommended_steps: list[GroundedStep]
    confirmation_checklist: list[str]
    reflection_hits: list[dict[str, Any]]
    memory_recall: list[dict[str, Any]]
    evidence_chain: list[EvidenceRef]
    hallucination_guard: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "matched_categories": self.matched_categories,
            "anti_pattern_alerts": self.anti_pattern_alerts,
            "recommended_steps": [s.to_dict() for s in self.recommended_steps],
            "confirmation_checklist": self.confirmation_checklist,
            "reflection_hits": self.reflection_hits,
            "memory_recall": self.memory_recall,
            "evidence_chain": [e.to_dict() for e in self.evidence_chain],
            "hallucination_guard": self.hallucination_guard,
        }


def _tokenize(text: str) -> set[str]:
    lowered = text.lower()
    tokens = set(re.findall(r"[a-z0-9_]{2,}", lowered))
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for n in (2, 3, 4):
            if len(chunk) >= n:
                tokens.update(chunk[i : i + n] for i in range(len(chunk) - n + 1))
    return tokens


def _keyword_hits(text: str, keywords: list[str]) -> list[str]:
    lowered = text.lower()
    return [kw for kw in keywords if kw.lower() in lowered]


def load_knowledge_base() -> dict[str, Any]:
    return json.loads(KNOWLEDGE_FILE.read_text(encoding="utf-8"))


def index_reflection_directories(dirs: list[str] | None = None) -> dict[str, Any]:
    """扫描用户配置或传入的训练反思/笔记 Markdown 目录，构建带精确锚点的可回溯索引。"""
    target_dirs = dirs if dirs is not None else load_config().knowledge_dirs
    records: list[dict[str, Any]] = []
    indexed_files = 0

    for d in target_dirs:
        root = Path(d)
        if not root.exists() or not root.is_dir():
            continue
        for md in sorted(root.rglob("*.md")):
            try:
                content = md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            indexed_files += 1
            sections = re.split(r"(?m)^(#{1,3}\s+.+)$", content)
            current_heading = md.stem
            buf = ""
            sec_idx = 0
            for part in sections:
                if re.match(r"^#{1,3}\s+", part):
                    if len(buf.strip()) >= 40:
                        sec_idx += 1
                        clean_txt = re.sub(r"\s+", " ", buf).strip()
                        records.append(
                            {
                                "id": f"{md.name}#{sec_idx}",
                                "file": md.name,
                                "path": str(md),
                                "heading": current_heading.lstrip("# ").strip(),
                                "excerpt": clean_txt[:420],
                                "tokens": sorted(_tokenize(f"{md.stem} {current_heading} {clean_txt[:600]}")),
                            }
                        )
                    current_heading = part.strip()
                    buf = ""
                else:
                    buf += "\n" + part
            if len(buf.strip()) >= 40:
                sec_idx += 1
                clean_txt = re.sub(r"\s+", " ", buf).strip()
                records.append(
                    {
                        "id": f"{md.name}#{sec_idx}",
                        "file": md.name,
                        "path": str(md),
                        "heading": current_heading.lstrip("# ").strip(),
                        "excerpt": clean_txt[:420],
                        "tokens": sorted(_tokenize(f"{md.stem} {current_heading} {clean_txt[:600]}")),
                    }
                )

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "source_dirs": target_dirs,
        "file_count": indexed_files,
        "section_count": len(records),
        "records": records,
    }
    REFLECTION_INDEX_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "updated_at": payload["updated_at"],
        "file_count": indexed_files,
        "section_count": len(records),
    }


def _load_reflection_records() -> list[dict[str, Any]]:
    if not REFLECTION_INDEX_FILE.exists():
        return []
    try:
        data = json.loads(REFLECTION_INDEX_FILE.read_text(encoding="utf-8"))
        return data.get("records") or []
    except (OSError, json.JSONDecodeError):
        return []


def search_reflections(query: str, limit: int = 5) -> list[dict[str, Any]]:
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    for rec in _load_reflection_records():
        r_tokens = set(rec.get("tokens") or [])
        if not r_tokens:
            continue
        inter = len(q_tokens & r_tokens)
        if inter == 0:
            continue
        score = inter / max(1, min(len(q_tokens), 60))
        if rec.get("file", "").startswith("00-"):
            score *= 0.4
        if score >= 0.06:
            scored.append((score, rec))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "id": rec["id"],
            "file": rec["file"],
            "path": rec["path"],
            "heading": rec["heading"],
            "score": round(score, 3),
            "excerpt": rec["excerpt"][:240],
        }
        for score, rec in scored[:limit]
    ]


def record_provenance_memory(entry: dict[str, Any]) -> dict[str, Any]:
    """将真实分析、参数选择或结果校验沉淀入可回溯记忆库。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    history = load_provenance_memory(limit=500)
    record = {
        "id": f"mem_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{len(history)+1}",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "query": (entry.get("query") or "").strip(),
        "categories": entry.get("categories") or [],
        "parameters": entry.get("parameters") or {},
        "verification_status": entry.get("verification_status", "unverified"),
        "notes": entry.get("notes", ""),
        "evidence_ids": entry.get("evidence_ids") or [],
    }
    history.insert(0, record)
    MEMORY_STORE_FILE.write_text(json.dumps(history[:500], ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def load_provenance_memory(limit: int = 50) -> list[dict[str, Any]]:
    if not MEMORY_STORE_FILE.exists():
        return []
    try:
        data = json.loads(MEMORY_STORE_FILE.read_text(encoding="utf-8"))
        return data[:limit] if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def recall_similar_memory(query: str, limit: int = 4) -> list[dict[str, Any]]:
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in load_provenance_memory(limit=300):
        m_tokens = _tokenize(f"{item.get('query', '')} {' '.join(item.get('categories') or [])} {item.get('notes', '')}")
        if not m_tokens:
            continue
        score = len(q_tokens & m_tokens) / max(1, len(q_tokens | m_tokens))
        if score >= 0.08:
            scored.append((score, item))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "id": item["id"],
            "timestamp": item["timestamp"],
            "score": round(score, 3),
            "query": item["query"][:180],
            "categories": item["categories"],
            "verification_status": item["verification_status"],
            "notes": item.get("notes", "")[:160],
        }
        for score, item in scored[:limit]
    ]


def analyze_with_provenance(query: str, checkup_summary: dict[str, Any] | None = None) -> GroundedAnalysisReport:
    """单一事实源分析引擎：输出强证据链绑定、零参数编造的分析方案。"""
    kb = load_knowledge_base()
    query_clean = (query or "").strip()
    evidence_chain: list[EvidenceRef] = []

    # 1. 反例护栏优先拦截
    anti_alerts: list[dict[str, Any]] = []
    blocked_categories: set[str] = set()
    for ap in kb.get("anti_patterns", []):
        matched = _keyword_hits(query_clean, ap.get("when_keywords") or [])
        unless = _keyword_hits(query_clean, ap.get("unless_keywords") or [])
        if matched and not unless:
            blocked_categories.add(ap.get("wrong_category", ""))
            anti_alerts.append(
                {
                    "id": ap["id"],
                    "wrong_category": ap["wrong_category"],
                    "matched": matched,
                    "message": ap["message"],
                }
            )
            evidence_chain.append(
                EvidenceRef("anti_pattern", ap["id"], f"反例拦截：{ap['wrong_category']}", ap["message"])
            )

    # 2. 匹配本体知识卡片
    matched_cards: list[tuple[float, dict[str, Any], list[str]]] = []
    for card in kb.get("cards", []):
        hits = _keyword_hits(query_clean, card.get("positive_keywords") or [])
        if not hits:
            continue
        cat = card.get("category", "")
        if cat in blocked_categories and len(hits) < 2:
            continue
        neg_hits = _keyword_hits(query_clean, card.get("negative_keywords") or [])
        if neg_hits and len(hits) < 2:
            continue
        score = min(0.99, 0.6 + 0.08 * len(hits))
        matched_cards.append((score, card, hits))
    matched_cards.sort(key=lambda x: x[0], reverse=True)

    # 3. 检索反思库与历史运行记忆
    reflections = search_reflections(query_clean, limit=5)
    for ref in reflections:
        evidence_chain.append(
            EvidenceRef("reflection_doc", ref["id"], f"{ref['file']} · {ref['heading']}", ref["excerpt"][:140])
        )

    recalled = recall_similar_memory(query_clean, limit=4)
    for mem in recalled:
        evidence_chain.append(
            EvidenceRef("run_memory", mem["id"], f"历史记忆 ({mem['verification_status']})", mem["query"][:120])
        )

    # 4. 结合空间体检结果加入真实数据证据
    confirmation_checklist: list[str] = []
    if checkup_summary:
        for alert in (checkup_summary.get("alerts") or [])[:5]:
            confirmation_checklist.append(f"【数据体检告警】{alert.get('message')} → {alert.get('suggestion')}")
            evidence_chain.append(
                EvidenceRef("data_checkup", alert.get("code", "CHECKUP"), alert.get("target", ""), alert.get("message", ""))
            )

    # 5. 组装强证据链推荐步骤
    steps: list[GroundedStep] = []
    matched_categories: list[str] = []
    step_no = 1
    for _, card, hits in matched_cards[:4]:
        matched_categories.append(card["category"])
        card_ev = EvidenceRef(
            "knowledge_card",
            card["id"],
            card["title"],
            f"命中领域特征词：{', '.join(hits[:6])}",
        )
        evidence_chain.append(card_ev)
        req_params = [f"【待人工确认】{p}" for p in (card.get("required_params") or [])]
        confirmation_checklist.extend(req_params)
        steps.append(
            GroundedStep(
                order=step_no,
                title=card["title"],
                arcgis_pro_path=card["arcgis_pro_route"],
                qgis_path=card["qgis_route"],
                checks=card.get("checks") or [],
                needs_confirmation=req_params,
                evidence_refs=[card_ev],
            )
        )
        step_no += 1

    if not steps:
        confirmation_checklist.append("【待人工确认】未命中高置信度领域卡片，请补充明确的研究目标、数据类型或核心指标。")

    # 去重确认清单
    seen_chk: set[str] = set()
    dedup_checklist = [x for x in confirmation_checklist if not (x in seen_chk or seen_chk.add(x))]

    guard_msg = (
        f"证据回溯已启用：本次共绑定 {len(evidence_chain)} 条可核查证据，"
        f"拦截 {len(anti_alerts)} 项易误判反例；所有未在数据中证实的阈值与参数均已强制标记【待人工确认】，严禁编造。"
    )

    return GroundedAnalysisReport(
        query=query_clean,
        matched_categories=matched_categories,
        anti_pattern_alerts=anti_alerts,
        recommended_steps=steps,
        confirmation_checklist=dedup_checklist,
        reflection_hits=reflections,
        memory_recall=recalled,
        evidence_chain=evidence_chain,
        hallucination_guard=guard_msg,
    )
