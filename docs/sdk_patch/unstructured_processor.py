import io
import os
from typing import Dict, List, Optional

from .base import FileProcessor


class UnstructuredProcessor(FileProcessor):
    """
    Unified generic file processing class that supports in-memory file processing.
    Uses unified internal methods to reduce code duplication.

    [HTN patch v4] 基于 Nexent 2.7.0 原版修改：
    _process_file 对 PDF 做【页级两段式多模态解析】——pdfminer 检测每页文本层：
      - 有文本层的页 → fast 策略（快）
      - 无文本层的扫描页 → DeepSeek vision 逐字转写（VLM，PoC char_recall 96.3%；
        tesseract 中文表格 OCR 质量不合格已弃用）
    依赖：DEEPSEEK_API_KEY 环境变量（compose 注入）、PyMuPDF+requests（data-process 镜像自带）；
    部署：compose 单文件挂载 SDK 补丁 + env 注入 key；
    回滚：删 compose 两行挂载即恢复原版。
    """

    def __init__(self):
        """Initialize generic file processor"""
        self.default_params = {
            "max_characters": 1536,
            "new_after_n_chars": 1024,
            "strategy": "fast",
            "skip_infer_table_types": [],
            "languages": ["chi_sim", "eng"],
            "task_id": "",
        }

    def process_file(self, file_data: bytes, chunking_strategy: str, filename: str, **params) -> List[Dict]:
        """
        Process file in memory (e.g., file fetched from MinIO) and return structured chunks.

        Args:
            file_data: File byte data
            chunking_strategy: Chunking strategy ("basic", "by_title", "none")
            filename: Filename
            **params: Additional processing parameters

        Returns:
            List of dictionaries containing processing results
        """
        return self._process_file(
            file_data=file_data, chunking_strategy=chunking_strategy, filename=filename, **params
        )

    def _process_file(
        self, file_data: bytes, chunking_strategy: str = "basic", filename: Optional[str] = None, **params
    ) -> List[Dict]:
        """
        Core file processing method that uniformly processes files from byte data.

        Args:
            file_data: File byte data
            chunking_strategy: Chunking strategy
            filename: Filename
            **params: Additional parameters

        Returns:
            List of standardized chunk dictionaries
        """

        # Validate input parameters
        if not file_data:
            raise ValueError("Must provide binary file_data")

        # Merge parameters
        processed_params = self._merge_params(params)

        if filename and filename.lower().endswith(".json"):
            elements = self._partition_json(
                file_data=file_data,
                max_characters=processed_params["max_characters"])
            return self._process_elements(elements, chunking_strategy, filename)

        # [HTN patch v2] 页级两段式解析（扫描件支持）：
        # PDF 按页检测文本层：有文本层的页走 fast；无文本层的扫描页合并页码后
        # 用 ocr_only 逐段 OCR（tesseract + chi_sim，无额外模型依赖）。
        # 解决混合型 PDF（部分页文本+部分页扫描图）扫描页被丢弃的问题。
        import io as _io

        from unstructured.partition.pdf import partition_pdf

        if filename and filename.lower().endswith(".pdf"):
            # 页级文本层检测（pdfminer.six：unstructured 自带依赖）
            try:
                from pdfminer.high_level import extract_pages

                def _page_char_counts(pdf_bytes):
                    counts = []
                    for page_layout in extract_pages(_io.BytesIO(pdf_bytes)):
                        n = sum(len(el.get_text()) for el in page_layout
                                if hasattr(el, "get_text"))
                        counts.append(n)
                    return counts

                counts = _page_char_counts(file_data)
                empty_pages = [i + 1 for i, n in enumerate(counts) if n < 20]
                text_pages = [i + 1 for i, n in enumerate(counts) if n >= 20]
            except Exception:
                empty_pages, text_pages = [], []

            if not text_pages and empty_pages:
                # 纯扫描件：整本 VLM 逐页转写
                elements = self._vlm_transcribe_pages(
                    file_data, empty_pages, filename)
                return self._process_elements(elements, chunking_strategy, filename)

            if empty_pages and text_pages:
                # 混合型：文本页 fast + 扫描页 VLM 转写，合并元素
                elements = []
                for start, end in self._page_ranges(text_pages):
                    kw = self._prepare_partition_kwargs(
                        file_data, chunking_strategy, dict(processed_params, strategy="fast"))
                    kw["pages"] = f"{start}-{end}"
                    elements.extend(partition_pdf(**kw))
                for start, end in self._page_ranges(empty_pages):
                    try:
                        elements.extend(self._vlm_transcribe_pages(
                            file_data, list(range(start, end + 1)), filename))
                    except Exception:
                        pass  # VLM 失败保留其余结果
                return self._process_elements(elements, chunking_strategy, filename)

            if not text_pages and not empty_pages:
                pass  # 页级检测失败，落到下方默认 fast

        # 默认路径：文本型文件（或页级检测失败时）用原 fast 逻辑
        from unstructured.partition.auto import partition
        fast_kwargs = self._prepare_partition_kwargs(
            file_data, chunking_strategy, processed_params)
        elements = partition(**fast_kwargs)
        return self._process_elements(elements, chunking_strategy, filename)

    def _merge_params(self, user_params: Dict) -> Dict:
        """
        Merge default parameters with user-provided parameters.

        Args:
            user_params: User-provided parameters

        Returns:
            Merged parameter dictionary
        """
        merged_params = self.default_params.copy()
        merged_params.update(user_params)
        return merged_params

    def _prepare_partition_kwargs(self, file_data: bytes, chunking_strategy: str, params: Dict) -> Dict:
        """
        Prepare parameters required for unstructured.partition.

        Args:
            file_data: File byte data
            chunking_strategy: Chunking strategy
            params: Processing parameters

        Returns:
            Parameter dictionary for partition function
        """
        # Base parameters
        partition_kwargs = {
            "max_characters": params["max_characters"],
            "new_after_n_chars": params["new_after_n_chars"],
            "strategy": params["strategy"],
            "skip_infer_table_types": params["skip_infer_table_types"],
            "languages": params.get("languages", ["chi_sim", "eng"]),
            "chunking_strategy": chunking_strategy if chunking_strategy != "none" else None,
        }

        # Set file input source
        partition_kwargs["file"] = io.BytesIO(file_data)

        return partition_kwargs

    def _process_elements(self, elements: List, chunking_strategy: str, filename: Optional[str]) -> List[Dict]:
        """
        Process partitioned elements to generate standardized document chunks.

        Args:
            elements: List of elements after unstructured partitioning
            chunking_strategy: Chunking strategy
            filename: Filename

        Returns:
            List of standardized document chunks
        """
        if chunking_strategy == "none":
            return self._create_single_document(elements, filename)
        else:
            return self._create_chunked_documents(elements, filename)

    @staticmethod
    def _page_ranges(pages):
        """[HTN] 连续页码合并为区间列表（VLM 分页转写用）"""
        pages = sorted(pages)
        ranges, start, prev = [], pages[0], pages[0]
        for p in pages[1:]:
            if p == prev + 1:
                prev = p
                continue
            ranges.append((start, prev))
            start = prev = p
        ranges.append((start, prev))
        return ranges

    def _create_single_document(self, elements: List, filename: Optional[str]) -> List[Dict]:
        """
        Create a single document (no chunking).

        Args:
            elements: List of document elements
            filename: Filename

        Returns:
            List containing a single document
        """
        full_text = "\n\n".join(
            [el.text for el in elements if hasattr(el, "text")])

        doc = {
            "content": full_text,
            "filename": filename,
        }

        # Add language information (if available)
        if elements and hasattr(elements[0], "metadata"):
            languages = elements[0].metadata.to_dict().get("languages")
            if languages:
                doc["language"] = languages[0]

        return [doc]

    def _create_chunked_documents(self, elements: List, filename: Optional[str]) -> List[Dict]:
        """
        Create chunked documents.

        Args:
            elements: List of document elements
            filename: Filename

        Returns:
            List of chunked documents
        """
        result = []

        for index, element in enumerate(elements):
            if not hasattr(element, "text"):
                continue

            doc = {
                "content": element.text,
                "filename": filename,
                "metadata": {"chunk_index": index, "element_type": type(element).__name__},
            }

            # Add language information
            if hasattr(element, "metadata"):
                metadata = element.metadata.to_dict()
                languages = metadata.get("languages")
                if languages:
                    doc["language"] = languages[0]

                # Add other useful metadata
                if "page_number" in metadata:
                    doc["metadata"]["page_number"] = metadata["page_number"]
                if "coordinates" in metadata:
                    doc["metadata"]["coordinates"] = metadata["coordinates"]

            result.append(doc)

        return result

    def get_supported_formats(self) -> List[str]:
        """
        Return list of supported file formats.

        Returns:
            List of supported file formats.
        """
        return [
            ".txt", ".pdf", ".docx", ".doc", ".html", ".htm", ".md", ".rtf", ".odt", ".pptx", ".ppt", ".json", ".epub", ".csv", ".xml"
        ]

    def validate_file_format(self, filename: str) -> bool:
        """
        Validate if file format is supported.

        Args:
            filename: Filename

        Returns:
            Whether the format is supported
        """
        if not filename:
            return False

        _, ext = os.path.splitext(filename.lower())
        return ext in self.get_supported_formats()

    def get_file_info(self, file_path: str) -> Dict:
        """
        Get basic information about the file.

        Args:
            file_path: File path

        Returns:
            Basic information about the file.
        """
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File does not exist: {file_path}")

        stat = os.stat(file_path)
        filename = os.path.basename(file_path)
        _, ext = os.path.splitext(filename)

        return {
            "filename": filename,
            "extension": ext.lower(),
            "size_bytes": stat.st_size,
            "is_supported": self.validate_file_format(filename),
            "created_time": stat.st_ctime,
            "modified_time": stat.st_mtime,
        }

    def _vlm_transcribe_pages(self, file_data: bytes, pages: List[int], filename: Optional[str]) -> List[Dict]:
        """
        [HTN] 扫描页 VLM 逐字转写（DeepSeek vision，多模态兜底）。
        tesseract 对中文表格扫描件质量不合格，改用 VLM（PoC 实测 char_recall 96.3%）。
        需要 DEEPSEEK_API_KEY 环境变量（compose 注入）。
        """
        import base64
        import requests as rq
        import pypdfium2 as pdfium  # data-process 镜像自带（poppler 绑定），替代未安装的 PyMuPDF

        api_key = os.environ.get("DEEPSEEK_API_KEY")
        if not api_key:
            raise RuntimeError("DEEPSEEK_API_KEY not configured for scanned-page VLM")

        doc = pdfium.PdfDocument(file_data)
        s = rq.Session()
        s.trust_env = False
        chunks = []
        try:
            for pno in pages:
                page = doc[pno - 1]
                scale = 150 / 72 if page.get_width() < 1000 else 100 / 72
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
                import io as _io
                buf = _io.BytesIO()
                pil_img.save(buf, format="JPEG", quality=85)
                img_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                resp = s.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}",
                             "Content-Type": "application/json; charset=utf-8"},
                    json={"model": "deepseek-flash", "max_tokens": 16000, "effort": "low",
                          "messages": [{"role": "user", "content": [
                              {"type": "image_url",
                               "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
                              {"type": "text",
                               "text": "请完整逐字转写图片中的所有文字内容（标题、正文、表格、图注），"
                                       "按原文结构用中文输出，表格用行名列出。不要添加任何解释。"}]}]},
                    timeout=240, allow_redirects=False)
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"].get("content") or ""
                if text.strip():
                    chunks.append({
                        "content": text,
                        "filename": filename,
                        "metadata": {"chunk_index": len(chunks),
                                     "element_type": "VLMScannedPage",
                                     "page_number": pno},
                    })
        finally:
            doc.close()
        return chunks

    def _partition_json(self, file_data: bytes, max_characters: int) -> List:
        """
        Partition JSON file content into CompositeElement chunks.

        This method provides a specialized JSON splitting strategy that:
        - Preserves top-level key-value integrity whenever possible
        - Falls back to plain text splitting when safe JSON boundaries cannot be found
        - Keeps output format consistent with unstructured partition results

        Args:
            file_data: Raw JSON file bytes
            max_characters: Maximum number of characters per chunk

        Returns:
            List of CompositeElement objects containing chunked text
        """
        from unstructured.documents.elements import CompositeElement
        from .json_chunk_processor import JSONChunkProcessor

        return [
            CompositeElement(text=chunk)
            for chunk in JSONChunkProcessor(max_characters).split(file_data)
            if chunk and chunk.strip()
        ]
