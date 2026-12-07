"""chunk overlap：跨块边界原文连续出现在相邻两块中"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from kg_mcp.doc_loader import load_and_chunk, smart_text_segmentation


def _para(i: int) -> str:
    """生成一段足够长、内容唯一的段落"""
    return f"段落{i}：员工{i}在公司{i % 3}任职，负责项目{i}的架构设计与评审工作，年度考核为优秀。" + f"细节{i}。" * 20


class TestSmartSegmentationOverlap:
    def test_adjacent_chunks_share_literal_overlap(self):
        """前块尾部原文 == 后块开头（连续拼接，无分隔符）"""
        text = "\n".join(_para(i) for i in range(6))
        chunks = smart_text_segmentation(text, max_chunk_size=300, min_chunk_size=100, overlap=50)
        assert len(chunks) >= 3
        for prev, cur in zip(chunks, chunks[1:]):
            tail = prev[-50:]
            assert cur.startswith(tail), f"后块开头不是前块尾部的连续拼接:\n  tail={tail!r}\n  head={cur[:50]!r}"

    def test_overlap_content_findable_in_both_chunks(self):
        """跨块边界的原文子串在两块中都能 find() 命中（evidence 定位的前提）"""
        text = "\n".join(_para(i) for i in range(6))
        chunks = smart_text_segmentation(text, max_chunk_size=300, min_chunk_size=100, overlap=50)
        # 取前块最后 30 个字符（overlap 区内），必然后块也有
        boundary_span = chunks[0][-30:]
        assert boundary_span in chunks[0] and boundary_span in chunks[1]

    def test_no_chunk_exceeds_max(self):
        text = "\n".join(_para(i) for i in range(6))
        chunks = smart_text_segmentation(text, max_chunk_size=300, min_chunk_size=100, overlap=50)
        assert all(len(c) <= 300 for c in chunks), [len(c) for c in chunks]

    def test_overlap_zero_disables(self):
        text = "\n".join(_para(i) for i in range(6))
        chunks = smart_text_segmentation(text, max_chunk_size=300, min_chunk_size=100, overlap=0)
        assert len(chunks) >= 2
        for prev, cur in zip(chunks, chunks[1:]):
            assert not cur.startswith(prev[-30:])

    def test_invalid_overlap_raises(self):
        import pytest
        with pytest.raises(ValueError):
            smart_text_segmentation("x" * 1000, max_chunk_size=100, min_chunk_size=50, overlap=100)

    def test_single_chunk_no_overlap_applied(self):
        text = _para(0)
        chunks = smart_text_segmentation(text, max_chunk_size=2000, min_chunk_size=500, overlap=200)
        assert len(chunks) == 1


class TestLoadAndChunkOverlap:
    def test_load_and_chunk_passes_overlap(self):
        doc = {"type": "text", "content": "\n".join(_para(i) for i in range(6))}
        chunks, err = load_and_chunk(doc, max_chunk_size=300, min_chunk_size=100, overlap=50)
        assert err is None
        for prev, cur in zip(chunks, chunks[1:]):
            assert cur.startswith(prev[-50:])

    def test_folder_loader_passes_overlap(self, tmp_path):
        for i in range(2):
            (tmp_path / f"doc{i}.txt").write_text(
                "\n".join(_para(j + i * 10) for j in range(4)), encoding="utf-8")
        doc = {"type": "folder", "path": str(tmp_path)}
        chunks, err = load_and_chunk(doc, max_chunk_size=300, min_chunk_size=100, overlap=50)
        assert err is None and len(chunks) >= 3
