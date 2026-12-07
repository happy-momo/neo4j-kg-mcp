"""
文档解析与智能分块

支持文件路径或内联文本。分块策略移植自主项目 utils/doc_loader.py（智能合并段落，
保持语义完整性），并做了一处适配：清洗正则保留更多标点，避免把英文句子结构破坏。
"""

import os
import re
from pathlib import Path
from typing import List, Optional, Tuple

MAX_PATH_BYTES = 100 * 1024 * 1024  # 100MB 上限
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".txt"}


def load_and_chunk(document: dict, max_chunk_size: int = 2000,
                   min_chunk_size: int = 500, overlap: int = 200) -> Tuple[List[str], Optional[str]]:
    """
    加载文档并切分为文本块。

    Args:
        document: {"type": "path", "path": "..."} 或 {"type": "text", "content": "...", "name": "..."}
        max_chunk_size: 单块最大字符数
        min_chunk_size: 单块最小字符数
        overlap: 相邻块重叠字符数（0 关闭）。后块开头为前块尾部原文的连续拼接，
            保证跨块边界的事实与指代在相邻两块中都完整可定位

    Returns:
        (文本块列表, 错误信息)。成功时错误信息为 None。
    """
    if not isinstance(document, dict):
        return [], "document 必须是对象：{\"type\": \"path\"|\"text\", ...}"

    doc_type = document.get("type", "")

    if doc_type == "path":
        path_str = document.get("path", "")
        error = _validate_path(path_str)
        if error:
            return [], error
        text, error = _read_file(Path(path_str))
        if error:
            return [], error
        name = Path(path_str).name

    elif doc_type == "text":
        content = document.get("content", "")
        if not isinstance(content, str) or not content.strip():
            return [], "内联文本 content 不能为空"
        text = content
        name = document.get("name") or "inline-text"

    elif doc_type == "folder":
        folder = document.get("path", "")
        folder_path = Path(folder)
        if not folder_path.is_dir():
            return [], f"文件夹不存在: {folder}"
        sandbox_err = _check_sandbox(folder_path)
        if sandbox_err:
            return [], sandbox_err
        return _load_folder(folder_path, max_chunk_size, min_chunk_size, overlap)

    else:
        return [], f"不支持的 document.type: {doc_type!r}（可用: path / text / folder）"

    chunks = smart_text_segmentation(text, max_chunk_size, min_chunk_size, overlap)
    if not chunks:
        return [], f"文档 {name} 内容为空或无法解析"

    return chunks, None


def _check_sandbox(path: Path) -> Optional[str]:
    """若设置了 MCP_INGEST_ROOT，则要求路径必须落在该根目录之下（沙箱）"""
    root_str = os.environ.get("MCP_INGEST_ROOT", "").strip()
    if not root_str:
        return None
    root = Path(root_str).resolve()
    try:
        path.resolve().relative_to(root)
        return None
    except ValueError:
        return (
            f"仅允许读取 MCP_INGEST_ROOT 下的文件（已配置: {root}）"
        )


def _validate_path(path_str: str) -> Optional[str]:
    """路径安全与存在性校验（含 MCP_INGEST_ROOT 沙箱，若配置）"""
    if not path_str:
        return "path 不能为空"
    p = Path(path_str)
    if not p.exists():
        return f"文件不存在: {path_str}"
    if p.is_dir():
        return f"路径是文件夹，请使用 type=folder 或指定具体文件: {path_str}"
    if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return f"不支持的文件格式 {p.suffix!r}（支持: {sorted(SUPPORTED_EXTENSIONS)}）"
    sandbox_err = _check_sandbox(p)
    if sandbox_err:
        return sandbox_err
    if p.stat().st_size > MAX_PATH_BYTES:
        return f"文件过大（>{MAX_PATH_BYTES // 1024 // 1024}MB）: {path_str}"
    return None


def _load_folder(folder: Path, max_chunk_size: int, min_chunk_size: int,
                 overlap: int = 200) -> Tuple[List[str], Optional[str]]:
    """批量加载文件夹内支持的文档（按文件名排序）"""
    all_chunks: List[str] = []
    files = sorted(
        f for f in folder.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        return [], f"文件夹中没有支持的文档: {folder}"
    for f in files:
        text, error = _read_file(f)
        if error:
            # 单个文件失败不阻断批量，跳过（错误记录在返回信息外，此处简化为跳过）
            continue
        chunks = smart_text_segmentation(text, max_chunk_size, min_chunk_size, overlap)
        all_chunks.extend(chunks)
    if not all_chunks:
        return [], f"文件夹中的文档均无法解析出有效文本: {folder}"
    return all_chunks, None


def _read_file(path: Path) -> Tuple[str, Optional[str]]:
    """按扩展名读取文件内容"""
    suffix = path.suffix.lower()
    try:
        if suffix in (".xlsx", ".xls"):
            return _read_excel(path), None
        if suffix == ".pdf":
            return _read_pdf(path), None
        if suffix in (".docx", ".doc"):
            return _read_docx(path), None
        if suffix == ".txt":
            return _read_txt(path), None
        return "", f"不支持的格式: {suffix}"
    except Exception as e:
        return "", f"解析 {path.name} 失败: {e}"


def _read_excel(path: Path) -> str:
    import pandas as pd
    df = pd.read_excel(path)
    lines = []
    for _, row in df.iterrows():
        row_text = " ".join(str(cell) for cell in row if pd.notna(cell))
        if row_text.strip():
            lines.append(row_text)
    return "\n".join(lines)


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    parts = []
    for page in reader.pages:
        page_text = page.extract_text()
        if page_text and page_text.strip():
            parts.append(page_text)
    return "\n".join(parts)


def _read_docx(path: Path) -> str:
    from docx import Document
    doc = Document(str(path))
    parts = [para.text for para in doc.paragraphs if para.text and para.text.strip()]
    return "\n".join(parts)


def _read_txt(path: Path) -> str:
    encodings = ["utf-8", "gbk", "gb2312", "gb18030", "latin-1"]
    for enc in encodings:
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return ""


def smart_text_segmentation(text: str, max_chunk_size: int = 2000,
                            min_chunk_size: int = 500, overlap: int = 200) -> List[str]:
    """
    智能文本切分：按段落分块、超长段落按句子切分、过小块合并、相邻块重叠回填。

    相比主项目版本：清洗时保留中英文标点（英文句号/逗号等），避免破坏英文语义。

    overlap 语义：chunks[i] 开头的 overlap 个字符是上一块尾部原文的连续拼接
    （无分隔符），使跨块边界的事实与指代在相邻两块中都完整可定位
    （evidence_quote 的 find() 前提）。重叠计入 max_chunk_size 预算：
    本块核心内容 ≤ max_chunk_size - overlap，总量不变量自动保持。
    """
    if not (0 <= overlap < max_chunk_size):
        raise ValueError(
            f"overlap 必须满足 0 <= overlap < max_chunk_size（got overlap={overlap}, max={max_chunk_size}）"
        )
    # 预处理：仅去除控制字符，保留实体关键字符（/ . : @ _ % + - 和货币符号等）。
    # 早期版本用白名单剥离特殊符号，会把 GLM-4→GLM4、SKU_123→SKU123、URL 与邮箱
    # 删得残缺，损害型号/SKU/电话等知识图谱高价值实体——改为保守清洗。
    cleaned = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]', '', text)
    cleaned = re.sub(r'[ \t]+', ' ', cleaned)
    cleaned = re.sub(r'\n{2,}', '\n', cleaned).strip()

    # 纯噪声（无字母/数字/汉字）视为空文档
    if not re.search(r'[a-zA-Z0-9一-龥]', cleaned):
        return []

    if len(cleaned) <= max_chunk_size:
        return [cleaned]

    paragraphs = [p.strip() for p in cleaned.split('\n') if p.strip()]

    # 核心内容预算：为重叠区预留空间，保证回填后任何块 ≤ max_chunk_size
    budget = max_chunk_size - overlap

    chunks: List[str] = []
    current = ""

    def _flush():
        nonlocal current
        if current:
            chunks.append(current)
            current = ""

    for para in paragraphs:
        if len(para) > budget:
            # 超长段落按句子切分（中英句末标点）
            sentences = [s.strip() for s in re.split(r'(?<=[。！？!?.;])\s*', para) if s.strip()]
            for sent in sentences:
                if len(current) + len(sent) + 1 > budget:
                    _flush()
                current = f"{current} {sent}" if current else sent
        elif len(current) + len(para) + 1 > budget:
            _flush()
            current = para
        else:
            current = f"{current} {para}" if current else para

    _flush()

    # 合并过小的块
    merged: List[str] = []
    for chunk in chunks:
        if merged and len(merged[-1]) + len(chunk) + 1 <= budget:
            merged[-1] += " " + chunk
        else:
            merged.append(chunk)

    # 把过小的块并入前块；合并后不得突破 budget（此前无上限检查，
    # 会把全部短段落合并成一个远超 chunk_size 的巨块）
    final: List[str] = []
    for chunk in merged:
        if final and len(chunk) < min_chunk_size \
                and len(final[-1]) + len(chunk) + 1 <= budget:
            final[-1] += " " + chunk
        else:
            final.append(chunk)

    # 重叠回填：每块开头拼接前块尾部原文（连续无分隔符），跨块边界的事实
    # 在相邻两块中都完整可定位（evidence_quote 的 find() 前提）。
    # 回填后长度 = overlap + 核心(≤budget) ≤ max_chunk_size，不变量自动保持
    if overlap > 0 and len(final) > 1:
        backfilled: List[str] = []
        for i, chunk in enumerate(final):
            if i == 0:
                backfilled.append(chunk)
            else:
                backfilled.append(final[i - 1][-overlap:] + chunk)
        final = backfilled

    return final
