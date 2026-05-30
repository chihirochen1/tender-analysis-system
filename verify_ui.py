"""
验证 UI — bidmind_tender_analyst PoC
端口 8000，上传招标文件 → 调用 analyze_tender → 展示结构化结果

启动命令：uvicorn verify_ui:app --reload
访问地址：http://localhost:8000
模型切换方式：仅修改 .env 内 LLM_PROVIDER 字段即可
完整依赖安装命令：
    pip install fastapi uvicorn python-docx pdfplumber python-dotenv openai anthropic textract
.doc 文件解析额外依赖说明：
    Windows：推荐安装 AntiWord 并配置 PATH，或安装 Microsoft Word 使用 win32com 备用方案
    若 .doc 解析失败，可注释 textract 相关代码，使用 win32com 备用方案
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 将项目 src 目录加入 sys.path，确保 bidmind_tender_analyst 包可导入
sys.path.insert(0, str(Path(__file__).parent / "src"))

# 优先加载 .env 环境变量（显式指定 UTF-8 编码，避免 Windows 下中文乱码）
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env", encoding="utf-8")

from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
import uvicorn

from bidmind_tender_analyst import analyze_tender
from bidmind_tender_analyst.llm_adapters import create_llm_port

app = FastAPI(title="TenderAnalyst PoC 验证 UI")


# ── docx 文件解析（使用 python-docx 库）────────────────────────────────────────

def _parse_docx(file_path: str) -> str:
    """使用 python-docx 解析 .docx 文件，提取纯文本内容。

    从文档所有段落中提取文本，过滤空行，返回完整文本。
    若 python-docx 未安装则给出明确提示。

    Args:
        file_path: .docx 文件的临时路径

    Returns:
        提取到的完整文本字符串

    Raises:
        HTTPException: 解析失败时返回友好错误信息
    """
    try:
        from docx import Document
    except ImportError:
        raise HTTPException(
            500,
            "docx 解析库未安装，请执行：pip install python-docx"
        )

    try:
        doc = Document(file_path)
        paragraphs = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if text:  # 过滤空行
                paragraphs.append(text)
        return "\n".join(paragraphs)
    except Exception as e:
        raise HTTPException(500, f"docx 文件解析失败: {e}")


def _parse_pdf(file_path: str) -> str:
    """使用 pdfplumber 解析 .pdf 文件，提取纯文本内容。

    逐页提取 PDF 文本，合并后过滤空行返回完整文本。
    若 pdfplumber 未安装则给出明确提示。

    Args:
        file_path: .pdf 文件的临时路径

    Returns:
        提取到的完整文本字符串

    Raises:
        HTTPException: 解析失败时返回友好错误信息
    """
    try:
        import pdfplumber
    except ImportError:
        raise HTTPException(
            500,
            "PDF 解析库未安装，请执行：pip install pdfplumber"
        )

    try:
        with pdfplumber.open(file_path) as pdf:
            pages_text: list[str] = []
            for page in pdf.pages:
                text = page.extract_text()
                if text and text.strip():
                    pages_text.append(text.strip())
            if not pages_text:
                raise HTTPException(422, "PDF 文件中未检测到文本内容，可能是扫描件或图片型 PDF")
            return "\n".join(pages_text)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"PDF 文件解析失败: {e}")


def _parse_txt(file_path: str) -> str:
    """解析 .txt 文件，自动尝试多种常见编码，避免乱码。

    依次尝试 utf-8、gbk、gb2312、latin-1 编码读取文件内容，
    使用 errors="replace" 避免解码失败，过滤空行后返回完整文本。
    若全部编码均无法产生有效文本，抛出友好错误提示。

    Args:
        file_path: .txt 文件的临时路径

    Returns:
        提取到的完整文本字符串

    Raises:
        HTTPException: 所有编码均失败时返回友好错误信息
    """
    # 按优先级排列的编码列表（中文环境优先）
    encodings = ["utf-8", "gbk", "gb2312", "latin-1"]

    try:
        raw_bytes = Path(file_path).read_bytes()
    except Exception as e:
        raise HTTPException(500, f"txt 文件读取失败: {e}")

    if not raw_bytes:
        raise HTTPException(422, "txt 文件为空，请检查文件内容")

    last_error: str | None = None

    for enc in encodings:
        try:
            text = raw_bytes.decode(enc, errors="replace")
            # 过滤空行，保留有效内容
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if lines:
                return "\n".join(lines)
        except Exception as e:
            last_error = str(e)
            continue

    # 所有编码尝试均失败
    raise HTTPException(
        422,
        f"txt 文件编码无法识别（已尝试: {', '.join(encodings)}），"
        f"请将文件保存为 UTF-8 格式后重新上传。"
        f"最后错误: {last_error}"
    )


def _parse_doc(file_path: str) -> str:
    """解析老版 .doc 文件（Word 97-2003 格式）。

    优先使用 textract 库解析，若 textract 不可用则自动降级到 Windows 平台
    的 win32com 方案（需安装 Microsoft Word），若均不可用则给出明确安装指引。

    Args:
        file_path: .doc 文件的临时路径

    Returns:
        提取到的完整文本字符串

    Raises:
        HTTPException: 所有方案均失败时返回友好错误信息
    """
    # ── 方案一：textract ──
    try:
        import textract
    except ImportError:
        pass  # 降级到备用方案
    else:
        try:
            raw = textract.process(file_path)
            text = raw.decode("utf-8", errors="ignore").strip()
            if text:
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                return "\n".join(lines)
        except Exception as e:
            # textract 解析失败，尝试降级
            pass

    # ── 方案二：win32com（仅 Windows + 已安装 Microsoft Word） ──
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        raise HTTPException(
            500,
            ".doc 文件解析失败：缺少 textract 且当前环境不支持 win32com。\n"
            "请执行以下任一操作：\n"
            "  1. pip install textract（需额外安装 AntiWord 并配置 PATH）\n"
            "  2. 安装 pywin32（pip install pywin32）并确保已安装 Microsoft Word\n"
            "  3. 将 .doc 文件另存为 .docx 格式后重新上传"
        )

    try:
        pythoncom.CoInitialize()
        word = win32com.client.Dispatch("Word.Application")
        word.Visible = False
        try:
            doc = word.Documents.Open(file_path)
            text = doc.Content.Text
            doc.Close()
            if text and text.strip():
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                return "\n".join(lines)
            raise HTTPException(422, ".doc 文件中未检测到文本内容")
        finally:
            word.Quit()
            pythoncom.CoUninitialize()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            500,
            f".doc 文件解析失败（win32com 方案）: {e}\n"
            "请尝试将 .doc 文件另存为 .docx 格式后重新上传，"
            "或执行 pip install textract 并安装 AntiWord。"
        )


# ── LLM 实例初始化 ─────────────────────────────────────────────────────────────

# 根据 LLM_PROVIDER 环境变量自动创建对应的 LLM 适配器实例
# 切换模型只需修改 .env 中的 LLM_PROVIDER 字段即可，无需改动代码
try:
    llm_port = create_llm_port()
except ValueError as e:
    # 提供商配置错误时给出明确提示，但不阻止应用启动（允许后续修正 .env）
    print(f"[WARN] LLM 实例初始化失败: {e}")
    llm_port = None
except Exception as e:
    print(f"[WARN] LLM 实例初始化异常: {e}")
    llm_port = None


# ── 路由 ───────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index():
    """根路由：返回文件上传页面。"""
    return HTMLResponse(content=HTML_PAGE)


@app.post("/analyze")
async def analyze_tender_endpoint(file: UploadFile = File(...)):
    """文件上传分析接口。

    接收招标文件（.docx / .doc / .pdf / .txt），提取文本后调用 LLM 分析，
    返回结构化的招标需求数据。

    Args:
        file: 上传的招标文件

    Returns:
        JSON 格式的结构化分析结果

    Raises:
        HTTPException: 文件格式不支持、解析失败或 LLM 未初始化时返回对应错误
    """
    # 1. 校验文件格式
    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".docx", ".doc", ".pdf", ".txt"):
        raise HTTPException(400, f"不支持的文件格式: {suffix}，仅支持 .docx / .doc / .pdf / .txt")

    # 2. 检查 LLM 实例是否可用
    if llm_port is None:
        raise HTTPException(
            500,
            "LLM 服务未初始化，请检查 .env 配置文件中的 LLM_PROVIDER 及相关密钥配置"
        )

    # 3. 将上传文件写入临时文件
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            content = await file.read()
            if not content:
                raise HTTPException(422, "上传文件为空，请选择有效文件")
            tmp.write(content)
            tmp_path = tmp.name
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"文件保存失败: {e}")

    # 4. 解析文件文本（根据扩展名自动匹配解析逻辑）
    try:
        if suffix == ".docx":
            text = _parse_docx(tmp_path)
        elif suffix == ".doc":
            text = _parse_doc(tmp_path)
        elif suffix == ".txt":
            text = _parse_txt(tmp_path)
        elif suffix == ".pdf":
            text = _parse_pdf(tmp_path)
        else:
            raise HTTPException(400, f"不支持的文件格式: {suffix}")

        if not text or not text.strip():
            raise HTTPException(422, "无法从文件中提取文本内容，文件可能为空或格式异常")

    except HTTPException:
        # 清理临时文件后重新抛出
        os.unlink(tmp_path)
        raise
    except Exception as e:
        os.unlink(tmp_path)
        raise HTTPException(500, f"文件解析失败: {e}")

    # 5. 调用 LLM 分析
    try:
        # 截断文本至 30000 字符，避免超出上下文窗口
        text_for_analysis = text[:30000] if len(text) > 30000 else text

        result = await analyze_tender(text_for_analysis, llm_port, max_tokens=32000)

    except Exception as e:
        os.unlink(tmp_path)
        raise HTTPException(500, f"LLM 分析失败: {e}")

    # 6. 清理临时文件
    try:
        os.unlink(tmp_path)
    except OSError:
        pass  # 文件可能已被系统清理，忽略错误

    # 7. 返回结构化结果
    return JSONResponse({
        "title": result.title,
        "deadline": result.deadline,
        "budget": result.budget,
        "text_length": len(text),
        "scoring_matrix": [
            {"item": s.item, "max_score": s.max_score,
             "criteria": s.criteria[:100], "source": s.source}
            for s in result.scoring_matrix
        ],
        "required_chapters": result.required_chapters,
        "disqualifiers": [
            {"rule": d.rule[:120], "risk": d.risk, "source": d.source}
            for d in result.disqualifiers
        ],
        "format_rules": result.format_rules,
        "format_spec": (
            {k: getattr(result.format_spec, k)
             for k in ("body_font", "body_font_size", "line_spacing",
                       "margin_left", "margin_right", "heading1_font", "heading1_size")}
            if result.format_spec else None
        ),
        "required_qualifications": [
            {"category": q.category, "name": q.name, "grade": q.grade,
             "quantity": q.quantity, "is_mandatory": q.is_mandatory,
             "necessity": q.necessity,
             "source": q.source, "score_weight": q.score_weight}
            for q in result.required_qualifications
        ],
        "stats": {
            "scoring_items": len(result.scoring_matrix),
            "chapters": len(result.required_chapters),
            "disqualifiers": len(result.disqualifiers),
            "qualifications": len(result.required_qualifications),
            "fatal_risk_count": sum(1 for q in result.required_qualifications if q.necessity == "fatal_risk"),
            "bonus_count": sum(1 for q in result.required_qualifications if q.necessity == "bonus"),
        }
    })


# ── HTML 页面（保持不变）───────────────────────────────────────────────────────

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<title>TenderAnalyst PoC 验证</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         background: #f5f5f5; color: #333; }
  .header { background: #1a1a2e; color: #fff; padding: 20px 32px; }
  .header h1 { font-size: 20px; font-weight: 600; }
  .header p { font-size: 13px; color: #aaa; margin-top: 4px; }
  .container { max-width: 1100px; margin: 32px auto; padding: 0 24px; }
  .upload-card { background: #fff; border-radius: 12px; padding: 32px;
                 box-shadow: 0 2px 8px rgba(0,0,0,.08); margin-bottom: 24px; }
  .drop-zone { border: 2px dashed #d0d0d0; border-radius: 8px; padding: 40px;
               text-align: center; cursor: pointer; transition: all .2s; }
  .drop-zone:hover, .drop-zone.drag { border-color: #4f46e5; background: #f0f0ff; }
  .drop-zone input { display: none; }
  .drop-zone .icon { font-size: 40px; margin-bottom: 12px; }
  .drop-zone p { color: #666; font-size: 14px; }
  .drop-zone .hint { font-size: 12px; color: #999; margin-top: 6px; }
  .btn { background: #4f46e5; color: #fff; border: none; padding: 10px 28px;
         border-radius: 6px; font-size: 14px; cursor: pointer; margin-top: 16px; }
  .btn:disabled { background: #aaa; cursor: not-allowed; }
  .btn:hover:not(:disabled) { background: #4338ca; }
  .status { margin-top: 12px; font-size: 13px; color: #666; min-height: 20px; }
  .status.error { color: #dc2626; }
  .results { display: none; }
  .stats-row { display: flex; gap: 16px; margin-bottom: 24px; flex-wrap: wrap; }
  .stat-card { background: #fff; border-radius: 10px; padding: 20px 24px;
               box-shadow: 0 2px 8px rgba(0,0,0,.06); flex: 1; min-width: 140px; }
  .stat-card .num { font-size: 32px; font-weight: 700; color: #4f46e5; }
  .stat-card .label { font-size: 12px; color: #888; margin-top: 4px; }
  .section { background: #fff; border-radius: 10px; padding: 24px;
             box-shadow: 0 2px 8px rgba(0,0,0,.06); margin-bottom: 16px; }
  .section h2 { font-size: 15px; font-weight: 600; margin-bottom: 16px;
                padding-bottom: 10px; border-bottom: 1px solid #f0f0f0; }
  .meta-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; }
  .meta-item label { font-size: 11px; color: #888; display: block; margin-bottom: 3px; }
  .meta-item span { font-size: 14px; font-weight: 500; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { background: #f8f8f8; padding: 8px 12px; text-align: left;
       font-weight: 600; color: #555; border-bottom: 2px solid #eee; }
  td { padding: 8px 12px; border-bottom: 1px solid #f0f0f0; vertical-align: top; }
  tr:last-child td { border-bottom: none; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 4px;
           font-size: 11px; font-weight: 600; }
  .badge.fatal { background: #fee2e2; color: #dc2626; }
  .badge.serious { background: #fef3c7; color: #d97706; }
  .badge.minor { background: #d1fae5; color: #059669; }
  .badge.yes { background: #dbeafe; color: #2563eb; }
  .badge.no { background: #f3f4f6; color: #6b7280; }
  .chapters-list { display: flex; flex-wrap: wrap; gap: 8px; }
  .chapter-tag { background: #ede9fe; color: #5b21b6; padding: 4px 12px;
                 border-radius: 20px; font-size: 13px; }
  .format-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 10px; }
  .format-item { background: #f8f8f8; border-radius: 6px; padding: 10px 14px; }
  .format-item label { font-size: 11px; color: #888; }
  .format-item span { display: block; font-size: 14px; font-weight: 500; margin-top: 2px; }
  .spinner { display: inline-block; width: 16px; height: 16px; border: 2px solid #ccc;
             border-top-color: #4f46e5; border-radius: 50%; animation: spin .8s linear infinite;
             vertical-align: middle; margin-right: 6px; }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
</head>
<body>
<div class="header">
  <h1>TenderAnalyst PoC 验证</h1>
  <p>bidmind_tender_analyst 模块 · 独立运行验证</p>
</div>
<div class="container">
  <div class="upload-card">
    <div class="drop-zone" id="dropZone" onclick="document.getElementById('fileInput').click()">
      <div class="icon">📄</div>
      <p>点击或拖拽招标文件到此处</p>
      <p class="hint">支持 .docx / .doc / .pdf / .txt</p>
      <input type="file" id="fileInput" accept=".docx,.doc,.pdf,.txt">
    </div>
    <div style="text-align:center">
      <button class="btn" id="analyzeBtn" disabled onclick="doAnalyze()">开始解析</button>
    </div>
    <div class="status" id="status"></div>
  </div>

  <div class="results" id="results">
    <div class="stats-row" id="statsRow"></div>
    <div class="section" id="metaSection"></div>
    <div class="section" id="scoringSection"></div>
    <div class="section" id="chaptersSection"></div>
    <div class="section" id="disqualSection"></div>
    <div class="section" id="qualSection"></div>
    <div class="section" id="formatSection"></div>
  </div>
</div>

<script>
let selectedFile = null;

const dropZone = document.getElementById('dropZone');
const fileInput = document.getElementById('fileInput');
const analyzeBtn = document.getElementById('analyzeBtn');
const status = document.getElementById('status');

fileInput.addEventListener('change', e => {
  if (e.target.files[0]) setFile(e.target.files[0]);
});
dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('drag'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('drag');
  if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]);
});

function setFile(f) {
  selectedFile = f;
  status.textContent = `已选择：${f.name}（${(f.size/1024).toFixed(1)} KB）`;
  status.className = 'status';
  analyzeBtn.disabled = false;
}

async function doAnalyze() {
  if (!selectedFile) return;
  analyzeBtn.disabled = true;
  status.innerHTML = '<span class="spinner"></span>解析中，请稍候...';
  status.className = 'status';
  document.getElementById('results').style.display = 'none';

  const fd = new FormData();
  fd.append('file', selectedFile);

  try {
    const resp = await fetch('/analyze', { method: 'POST', body: fd });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || '解析失败');
    renderResults(data);
    status.textContent = `✅ 解析完成（文本 ${data.text_length} 字）`;
  } catch(e) {
    status.textContent = '❌ ' + e.message;
    status.className = 'status error';
  } finally {
    analyzeBtn.disabled = false;
  }
}

function renderResults(d) {
  const s = d.stats;
  document.getElementById('statsRow').innerHTML = [
    ['评分项', s.scoring_items, '#4f46e5'],
    ['必须章节', s.chapters, '#0891b2'],
    ['废标条款', s.disqualifiers, '#dc2626'],
    ['资质要求', s.qualifications, '#059669'],
  ].map(([label, num, color]) => `
    <div class="stat-card">
      <div class="num" style="color:${color}">${num}</div>
      <div class="label">${label}</div>
    </div>`).join('');

  document.getElementById('metaSection').innerHTML = `
    <h2>基本信息</h2>
    <div class="meta-grid">
      <div class="meta-item"><label>项目名称</label><span>${d.title}</span></div>
      <div class="meta-item"><label>截止时间</label><span>${d.deadline || '—'}</span></div>
      <div class="meta-item"><label>预算金额</label><span>${d.budget || '—'}</span></div>
    </div>`;

  document.getElementById('scoringSection').innerHTML = `
    <h2>评分项（${d.scoring_matrix.length} 条）</h2>
    ${d.scoring_matrix.length ? `<table>
      <tr><th>子项</th><th>分值</th><th>评分细则</th><th>来源</th></tr>
      ${d.scoring_matrix.map(r => `<tr>
        <td>${r.item}</td>
        <td><strong>${r.max_score}</strong></td>
        <td>${r.criteria}</td>
        <td style="color:#888;font-size:12px">${r.source}</td>
      </tr>`).join('')}
    </table>` : '<p style="color:#999;font-size:13px">无评分项</p>'}`;

  document.getElementById('chaptersSection').innerHTML = `
    <h2>必须章节（${d.required_chapters.length} 个）</h2>
    <div class="chapters-list">
      ${d.required_chapters.map((c,i) => `<span class="chapter-tag">${i+1}. ${c}</span>`).join('')}
    </div>`;

  document.getElementById('disqualSection').innerHTML = `
    <h2>废标条款（${d.disqualifiers.length} 条）</h2>
    ${d.disqualifiers.length ? `<table>
      <tr><th>条款原文</th><th>风险级别</th><th>来源</th></tr>
      ${d.disqualifiers.map(r => `<tr>
        <td>${r.rule}</td>
        <td><span class="badge ${r.risk}">${r.risk}</span></td>
        <td style="color:#888;font-size:12px">${r.source}</td>
      </tr>`).join('')}
    </table>` : '<p style="color:#999;font-size:13px">无废标条款</p>'}`;

  document.getElementById('qualSection').innerHTML = `
    <h2>资质证明材料清单</h2>
    <p style="font-size:13px;color:#666;margin-bottom:16px">AI 已提取所有需要准备的资质材料，请审查后确认继续（可增删修改）</p>
    <div style="display:flex;gap:24px;margin-bottom:20px;align-items:baseline">
      <span style="font-size:28px;font-weight:700">${d.required_qualifications.length}</span>
      <span style="font-size:13px;color:#555">共 ${d.required_qualifications.length} 项材料</span>
      <span style="font-size:22px;font-weight:700;color:#dc2626">${d.stats.fatal_risk_count}</span>
      <span style="font-size:13px;color:#dc2626">废标风险项</span>
      <span style="font-size:22px;font-weight:700;color:#d97706">${d.stats.bonus_count}</span>
      <span style="font-size:13px;color:#d97706">加分项</span>
    </div>
    ${d.required_qualifications.length ? `<table>
      <tr><th style="width:100px">类别</th><th>材料名称及要求</th><th style="width:90px">必要性</th></tr>
      ${d.required_qualifications.map(r => {
        const catMap = {enterprise_cert:'企业证书',personnel_cert:'人员证书',performance:'业绩',equipment:'设备报告'};
        const cat = catMap[r.category] || r.category;
        const nMap = {fatal_risk:['废标风险','fatal'],bonus:['加分项','serious'],required:['必要材料','minor']};
        const [nLabel, nClass] = nMap[r.necessity] || ['必要材料','minor'];
        return '<tr><td style="color:#888;font-size:12px">' + cat + '</td><td>' + r.name + (r.score_weight > 0 ? ' <span style="color:#d97706;font-size:11px">+' + r.score_weight + '分</span>' : '') + '</td><td><span class="badge ' + nClass + '">' + nLabel + '</span></td></tr>';
      }).join('')}
    </table>` : '<p style="color:#999;font-size:13px">无资质要求</p>'}`;

  const fs = d.format_spec;
  document.getElementById('formatSection').innerHTML = `
    <h2>编制规范</h2>
    ${d.format_rules.length ? `<ul style="margin-bottom:16px;padding-left:20px">
      ${d.format_rules.map(r => `<li style="font-size:13px;margin-bottom:4px">${r}</li>`).join('')}
    </ul>` : ''}
    ${fs ? `<div class="format-grid">
      ${[['正文字体', fs.body_font], ['字号', fs.body_font_size ? fs.body_font_size+'pt' : '—'],
         ['行距', fs.line_spacing || '—'], ['左边距', fs.margin_left ? fs.margin_left+'cm' : '—'],
         ['右边距', fs.margin_right ? fs.margin_right+'cm' : '—'],
         ['标题字体', fs.heading1_font], ['标题字号', fs.heading1_size ? fs.heading1_size+'pt' : '—']]
        .map(([l,v]) => `<div class="format-item"><label>${l}</label><span>${v || '—'}</span></div>`).join('')}
    </div>` : '<p style="color:#999;font-size:13px">无格式规范</p>'}`;

  document.getElementById('results').style.display = 'block';
}
</script>
</body>
</html>"""


if __name__ == "__main__":
    # 启动命令：uvicorn verify_ui:app --reload
    # 访问地址：http://localhost:8000
    # 模型切换方式：仅修改 .env 内 LLM_PROVIDER 字段即可
    #
    # 完整依赖安装命令：
    #   pip install fastapi uvicorn python-docx pdfplumber python-dotenv openai anthropic
    #   pip install textract pywin32
    #
    # .doc 文件解析额外依赖：
    #   Windows：推荐安装 AntiWord 并配置 PATH，或安装 Microsoft Word 使用 win32com 备用方案
    #   若 .doc 解析失败，可注释 textract 相关代码，使用 win32com 备用方案
    # uvicorn.run(app, host="0.0.0.0", port=8000, reload=False)
    uvicorn.run(app, host="localhost", port=8000, reload=False)
