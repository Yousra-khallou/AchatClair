Here is the consolidated Markdown documentation. It is structured to be concise, impactful, and ready to be dropped directly into your project's `README.md` or used as a summary for your defense.

***

# 🧠 MinerU Integration & Evaluation (AchatClair)

## 1. What is MinerU exactly?
MinerU is **not a single AI model**, but a Python **framework (orchestrator)** that combines multiple specialized AI models to extract text and structure from documents. 
*   **Analogy**: It acts as a "conductor" that directs different "musicians" (Layout analysis, OCR, and VLM) to transform a raw image into structured data.

## 2. The Processing Pipeline
1.  **Layout Analysis**: Detects where tables, titles, and paragraphs are located on the image.
2.  **OCR (Optical Character Recognition)**: Reads the actual text characters inside the detected zones.
3.  **VLM (Vision-Language Model)**: (Used in the `advanced` tier) "Looks" at the whole image to understand complex layouts and resolve ambiguities like tables without borders.
4.  **Output Generation**: Assembles the results into text (Markdown/HTML) or structured JSON.

## 3. Models Used & How to Specify Them
By default, the `advanced` tier uses specific models, but MinerU allows you to choose the execution engine (backend) for performance tuning.

| Component | Default Models / Engine | How to customize (Environment Variables) |
| :--- | :--- | :--- |
| **Small Models** (Layout, OCR) | PP-DocLayoutV2, PP-OCRv6 (via ONNX) | `export MINERU_MODEL_SMALL_BACKEND=torch` |
| **VLM Engine** | `llama.cpp` (runs models like Qwen-VL) | `export MINERU_MODEL_VLM_ENGINE=vllm` |

*You can set these variables in Colab before running the script to force MinerU to use specific GPU-optimized engines (like PyTorch or vLLM).*

---

## 4. Test Results (Advanced Tier on Google Colab)
*   **Hardware**: NVIDIA T4 GPU (16GB VRAM).
*   **Performance**: Execution time successfully measured per image using `time.perf_counter()`.
*   **Metadata**: Execution time, model tier, and parse mode are now automatically saved as a `_metadata.json` file alongside the extracted text.
*   **Output Formats**: We observed that MinerU adapts its output format based on the document's complexity:
    *   *Simple tables*: Generated clean **Markdown** (`| Column | Column |`).
    *   *Complex tables (merged cells)*: Generated **HTML** (`<table><tr><td...`).
    *   *Undefined structures*: Generated raw **JSON** blocks.

## 5. Problems Encountered & Solutions
*   **Async Event Loop Error**: Calling `parser.parse()` in Colab caused a `RuntimeError`. *Solution*: Used `await parse_async()` instead.
*   **Silent CPU Fallback**: The model initially ran on CPU (extremely slow) due to missing GPU allocation. *Solution*: Verify `nvidia-smi` and set Colab runtime to T4 GPU.
*   **Inconsistent Output Format**: The AI sometimes returns HTML or JSON instead of Markdown. *Solution*: Instead of relying on `result.markdown()`, we parse the `result.to_dict()` and extract text blocks manually to ensure clean `.md` files.

## 6. Why this is EXCELLENT for AchatClair (Positive Points)
1.  **Perfect Fit for the Architecture**: Our project rule is *"AI extracts, Code controls, Human validates."* MinerU handles the heavy, unpredictable extraction phase perfectly.
2.  **Robustness on Messy Data**: The `advanced` VLM successfully reads poorly scanned documents and complex tables that traditional OCR would fail on.
3.  **Highly Configurable**: We are not locked into one engine; we can swap the backend (ONNX vs Torch) or inference engine (llama.cpp vs vLLM) to optimize for cost or speed.
4.  **Structured JSON Output**: The true value is the `bbox` (coordinates) and page structures hidden in the JSON, which allow us to trace back *where* exactly the AI found a price or a quantity for the human validation step.