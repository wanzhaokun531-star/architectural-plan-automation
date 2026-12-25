"""网站图纸收尾。只绑定本次明确登记的文件，不扫描候选，不决定是否签发。"""
import argparse
import hashlib
import json
import ntpath
from pathlib import Path, WindowsPath
import re
import stat


# 与接单器的预览过滤条件一致。DWG 允许工程名称包含同样的字样。
PROCESS_PDF = re.compile(
    r"彩色|彩打|彩印|彩图|初印|试印|分幅|分册|单页|逐页|样张|校样|过程|草稿|subvolume|"
    r"(?:^|[/_. -])(?:colou?r|clr|preprint|draft|preview-pages|pages?|sheets?|"
    r"individual|plots?|partial|volume|split)(?:[/_. -]|\d|$)", re.I)
# v6.1 的 restrictedPath 按单个路径组成部分匹配。历史目录和本版取件名共用。
RESERVED_PART = re.compile(
    r"^(?:inputs?|private|logs?|\.git|\.ssh|node_modules|appdata|system32)(?:\.|$)|"
    r"^(?:credentials?|secrets?|auth[_-]?tokens?|session[_-]?cookies?|vault)(?:\b|_)|"
    r"(?:^|\.)(?:env|pem|key|p12|pfx|jks|kdbx|ppk|log|jsonl)(?:\.|$)|"
    r"(?:^|[_. -])(?:id_(?:rsa|ed25519|ecdsa)|(?:private|secret)[_-]?key|stdout|stderr|"
    r"codex[-_]?trace|app[-_]?server[-_]?log|debug[-_]?dump|worker[-_]?trace)(?:[_. -]|$)|"
    r"^(?:passwords?|tokens?|cookies?)(?:[_. -].*)?\.(?:json|txt|csv|md|xml)$", re.I | re.ASCII)
VERSION = re.compile(r"(?:^|[^0-9a-z])v([0-9]{1,9})(?![0-9])", re.I)
EXT = {"dwg": ".dwg", "bw_preview_pdf": ".pdf"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value),
            "需要实物的完整 SHA-256")
    return value.lower()


# 接单器遍历 outputs 根和 owner 下的文件。版本只用于报告冲突。
def delivery_files(outputs):
    for path in outputs.iterdir():
        if path.name == "owner" and path.is_dir():
            require(not is_link(path.lstat()), "本人取件目录不能是链接")
            pending = [path]
            while pending:
                for child in pending.pop().iterdir():
                    info = child.lstat()
                    if is_link(info):
                        continue
                    if stat.S_ISDIR(info.st_mode) and not RESERVED_PART.search(child.name):
                        pending.append(child)
                    elif stat.S_ISREG(info.st_mode):
                        yield child
        elif stat.S_ISREG(path.lstat().st_mode):
            yield path


def check_versions(outputs, version, dwg, pdf, issued):
    """接单器先取最高版本。只报干扰项，不从目录中挑图或删除文件。"""
    current = int(version[1:])
    for candidate in delivery_files(outputs):
        ext = candidate.suffix.lower()
        if ext not in EXT.values():
            continue
        info = candidate.lstat()
        if is_link(info) or not stat.S_ISREG(info.st_mode) or not info.st_size:
            continue
        if issued and candidate.parent == outputs:
            # 签发读取根目录。未声明的单件也可能被接单器当作正式文件。
            require((dwg if ext == ".dwg" else pdf) is not None,
                    "根目录有未登记的签发文件，请将过程件另存到工作区")
        name = candidate.relative_to(outputs).as_posix()
        if info.st_nlink != 1 or RESERVED_PART.search(candidate.name) or PROCESS_PDF.search(name):
            continue
        tag = VERSION.search(name) or re.search(r"(?:^|/)f([0-9]{1,9})(?:/|$)", name, re.I)
        rank = int(tag[1]) if tag else 0
        require(rank <= current, "交付目录还有更高版本，请核对本轮实际成品")
        if ext == ".dwg" and not dwg:
            require(0 < rank < current, "只交预览时请先将无关主图另存到工作区，避免被误取")
            # v6.1 在本版没有主图时，会排除来源与任何低版本 DWG 相同的预览。
            require(file_sha256(candidate, info) != pdf["sourceDwgSha256"],
                    f"只交预览时与旧版主图 {name} 同源，接单器会排除该 PDF。请核对本轮保存和实打记录")


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def file_sha256(path, info, role=None):
    """旧图仅比对内容，不把它当成本版交付物检验文件头。"""
    h = hashlib.sha256()
    with path.open("rb") as stream:
        header = stream.read(6)
        if role is not None:
            require(re.fullmatch(rb"AC10[0-9]{2}", header) if role == "dwg" else header.startswith(b"%PDF-"),
                    "文件头与接单器要求的实物类型不一致")
        h.update(header)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    after = path.lstat()
    require(info.st_size == after.st_size and info.st_mtime_ns == after.st_mtime_ns
            and info.st_ino == after.st_ino, "文件正在变化，请在保存关闭后重试")
    return h.hexdigest()


def read_artifact(root, name, issued, version, role):
    require(isinstance(name, str) and not re.search(r"[\\:\x00-\x1f]", name),
            "file 必须是相对 outputs 的正斜杠路径")
    parts = name.split("/")
    require(all(part and not part.endswith((".", " ")) for part in parts)
            and parts[:-1] == ([] if issued else ["owner", version])
            and Path(parts[-1]).suffix.lower() == EXT[role], "文件位置、版本或角色不符")
    require(version is None or not RESERVED_PART.search(parts[-1]),
            "接单器会过滤该取件文件名，请按本单真实成果命名")
    # 选件时路径中的首个 vN 优先于记录中的版本。
    tag = VERSION.search(name)
    require(version is None or not tag or tag[1] == version[1:], "文件名的版本与 latestVersion 冲突")
    require(role != "bw_preview_pdf" or not PROCESS_PDF.search(name),
            "彩色或过程件不能用作网站黑白合订预览")
    path = root
    for part in ["", *parts]:
        if part and version is not None:
            require(any(p.name == part for p in path.iterdir()), "清单路径须与实物大小写完全一致")
        path = path / part
        info = path.lstat()
        require(not is_link(info), "交付路径不能经过链接")
    require(stat.S_ISREG(info.st_mode) and info.st_size > 0 and info.st_nlink == 1,
            "需要独立、非空的本版实物")
    return file_sha256(path, info, role), info.st_size


# 平面终核允许带授权遗留交付。检查通过、正式签发、本人取件是三件事。
REVIEW_STATES = ("all_passed", "authorized_pending_delivery")
CANDIDATE = "candidate_unreviewed"


# v6.1 的 siteRequirements 只对这两套技能单独签发 DWG。使用安装目录，不读草案自报的专业。
SKILL = Path(__file__).resolve().parents[1].name.lower()
FORMAL_PREVIEW = SKILL not in ("concrete-frame-dwg", "masonry-dwg")


def receipt_files(row):
    """原生发布可能给主图或合订件改名。核对本版图纸，不把核对单等附件当作图纸。"""
    if "mergedPDF" in row:
        item = row["mergedPDF"]
        require(isinstance(item, dict), "请核对合订 PDF 回执")
        yield "pdf", item
    for field in ("issuedFiles", "deliveryFiles", "verifiedDeliverySources"):
        items = row.get(field, [])
        require(isinstance(items, list), field + " 必须是本版文件列表")
        for item in items:
            if isinstance(item, str):
                continue  # 只有文件名时没有可供比对的摘要。
            require(isinstance(item, dict), field + " 明细格式有误")
            roles = {ntpath.splitext(str(item.get(k, "")))[1].lower()[1:] for k in ("file", "name", "path")}
            roles.intersection_update(("dwg", "pdf"))
            role = item.get("role")
            if role in ("dwg", "pdf", "bw_preview_pdf"):
                roles.add("dwg" if role == "dwg" else "pdf")
            require(len(roles) <= 1, "签发明细中的文件类型冲突")
            if roles:
                yield roles.pop(), item


def job_evidence(row, issued):
    """只展开当前任务和 cad_plan_mcp_server 的工具响应，不追溯历史、输入或上一次尝试。"""
    result = row.get("result")
    if row.get("jsonrpc") == "2.0" and issued:
        require(isinstance(result, dict) and not row.get("error"), "MCP 调用没有返回签发结果")
    if "content" in row and "isError" in row:
        # tools/call 的原始响应把任务快照编码为一段 JSON 文本。
        content = row["content"]
        require(not issued or row["isError"] is False, "MCP 报错不能作为签发依据")
        require(isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
                and content[0].get("type") == "text" and isinstance(content[0].get("text"), str),
                "无法识别 MCP 工具回执，请核对本次任务快照")
        snapshot = json.loads(content[0]["text"])
        require(isinstance(snapshot, dict) and (not issued or "result" in snapshot),
                "MCP 工具回执缺少本次任务结果")
        yield snapshot
    # 首次返回、轮询、幂等重放、从封存目录恢复都使用同一层 result。
    if str(row.get("kind", "")).startswith("cad_plan_") or "jobStatus" in row or (
            "jobId" in row and "result" in row):
        if issued:
            require(all(row.get(k, "succeeded") == "succeeded" for k in ("status", "jobStatus"))
                    and not row.get("error") and isinstance(result, dict)
                    and result.get("published") is True, "MCP 任务未成功发布本版图纸")
            summary = result.get("reviewSummary") or {}
            gate = result.get("releaseAdmission") or {}
            require(isinstance(summary, dict) and isinstance(gate, dict), "MCP 审查或签发结果格式有误")
            require("drawingSHA256" in result or "drawingSHA256" in summary or "expectedDrawingSHA256" in gate,
                    "MCP 发布结果缺少主图摘要")
            states = [part["releaseState"] for part in (row, result, summary, gate)
                      if part.get("releaseState") is not None]
            require(all(state == states[0] for state in states),
                    "MCP 任务、审查与发布结果的 releaseState 不一致")
        if row.get("targetMeta") is not None:
            yield row["targetMeta"]
    if isinstance(result, dict):
        yield result


def check_issuance(doc, issued, dwg, pdf):
    """只追本版签发依据。原建筑图、复核依据、授权书及历史记录的摘要都不是终图摘要。"""
    pending = [doc]
    recovered = []
    signed_pdf = False
    while pending:
        row = pending.pop()
        require(isinstance(row, dict), "请核对本版签发回执格式")
        pending.extend(job_evidence(row, issued))
        issuance = row.get("issuance", {})
        require(isinstance(issuance, dict) and issuance.get("status") in
                (None, "issued" if issued else "not_issued"), "issuance 与签发状态不一致")
        for key in ("issuance", "professionalReview", "reviewSummary", "releaseAdmission", "reviewData",
                    "formalArtifacts", "authorizedPending", "pendingAuthorization"):
            if row.get(key) is not None:
                pending.append(row[key])
        for field in ("formalIssued", "published", "signed"):
            require(row.get(field, issued) is issued, field + " 与签发状态不一致")
        if "issuedFiles" in row:
            files = row["issuedFiles"]
            require(isinstance(files, list) and bool(files) == issued, "issuedFiles 与签发状态不一致")
        state = row.get("releaseState")
        if not issued:
            require(state in (None, "rejected", CANDIDATE, *REVIEW_STATES),
                    "未签发与 releaseState 不一致，请核对原回执")
            continue
        require(state in (None, *REVIEW_STATES)
                and str(row.get("stage", "")).strip().lower() != "candidate"
                and row.get("independentFinalReviewPending", False) is False
                and row.get("verified", True) is True and row.get("canPublish", True) is True,
                "候选、待核或拒签回执不能登记为正式签发，请核对本版签发依据")
        if row.get("recoveredFromSealedDelivery") is True:
            recovered.append(state)
        for field, value in row.items():
            if field.lower() in ("drawingsha256", "expecteddrawingsha256", "dwgsha256"):
                require(dwg and digest(value) == dwg["sha256"], field + " 与本版签发主图不一致")
            if pdf and field.lower() in ("previewsha256", "pdfsha256"):
                require(digest(value) == pdf["sha256"], field + " 与本版合订预览不一致")
        for role, item in receipt_files(row):
            selected = dwg if role == "dwg" else pdf
            if not selected:
                continue
            for field, value in item.items():
                if field.lower() == "sha256":
                    require(digest(value) == selected["sha256"], "签发文件摘要与本版实物不一致")
                    if role == "pdf":
                        signed_pdf = True
                if role == "pdf" and field.lower() == "sourcedwgsha256":
                    require(digest(value) == pdf["sourceDwgSha256"], "签发预览来源与本版主图不一致")
            if role == "dwg" or FORMAL_PREVIEW:
                pending.append(item)
    return recovered, signed_pdf


def bind_recovered_preview(result, receipt, states, pdf):
    """旧恢复快照只有主图摘要。用同批终核记录补证，不能拿本次选件或打印摘要替代签发依据。"""
    artifacts = receipt.get("formalArtifacts")
    merged = artifacts.get("mergedPDF") if isinstance(artifacts, dict) else None
    require(receipt.get("verified") is True and receipt.get("releaseState") in REVIEW_STATES
            and all(s in (None, receipt["releaseState"]) for s in states)
            and isinstance(merged, dict) and merged.get("sha256")
            and digest(merged["sha256"]) == pdf["sha256"],
            "恢复回执缺少同批签发的合订 PDF 摘要，请用原批次 review.json 作为 --saved 依据")
    # 只保留已核实的摘要供独立 check 复读，不复制审核目录、改写原回执或覆盖已有字段。
    existing = result.get("formalArtifacts", {})
    require(isinstance(existing, dict) and "mergedPDF" not in existing, "请核对原有合订 PDF 签发依据")
    result["formalArtifacts"] = dict(existing, mergedPDF={"sha256": merged["sha256"]})


def website_status(doc, issued):
    require(isinstance(issued, bool), "请明确本版真实签发状态 formalIssued")
    result = dict(doc)
    # v6.1 的未签发收尾只接受空状态或真实的 rejected，不能把候选改写成拒签。
    state = doc.get("releaseState")
    if not issued and state in (CANDIDATE, *REVIEW_STATES):
        review = doc.get("professionalReview", {})
        require(isinstance(review, dict) and review.get("releaseState", state) == state,
                "专业记录已有不同的 releaseState，请核对原回执")
        result["professionalReview"] = dict(review, releaseState=result.pop("releaseState"))
    return result


def text(value, limit=None):
    return isinstance(value, str) and bool(re.search(r"[^\s\ufeff]", value[:limit]))


def issue_text(issue):
    if not isinstance(issue, dict):
        return None
    return issue.get("message") if issue.get("summary") is None else issue["summary"]


def stair_index(doc):
    """按 v6.1 siteHandoff → stairIndex 核对实填索引，不从图数或交付范围推定缺项。"""
    drawn, missing = doc.get("drawn"), doc.get("missing")
    require(isinstance(drawn, list) and drawn, "楼梯正式交接须在 drawn 中列出已出视图")
    require(isinstance(missing, list), "楼梯正式交接须提供 missing 数组，确无缺项才填 []")
    for view in drawn:
        require(isinstance(view, dict) and text(view.get("name")) and text(view.get("location")),
                "楼梯 drawn 视图须注明 name 和 location")
        page = view.get("page")
        require(type(page) in (int, float) and 1 <= page <= 2**53 - 1 and int(page) == page,
                "楼梯 drawn 视图须注明实际正整数页号 page")
        box = view.get("bounds")
        if box is not None:
            require(isinstance(box, list) and len(box) == 4
                    and all(type(n) in (int, float) and 0 <= n <= 1 for n in box)
                    and box[0] < box[2] and box[1] < box[3], "请核对楼梯视图定位框 bounds")
    if missing:
        require(text(doc.get("reason")), "楼梯有缺项时须填写总原因 reason")
        for item in missing:
            require(isinstance(item, dict) and all(text(item.get(k)) for k in ("name", "location", "reason")),
                    "楼梯 missing 每项须注明 name、location 和 reason")
    # 接单器从 summary 或 message 提取说明，签发索引还需要非空编号。
    issues = doc.get("residualIssues", [])
    require(isinstance(issues, list), "楼梯 residualIssues 须为数组")
    for issue in issues:
        require(text(issue_text(issue), 500) and text(issue.get("code"), 60),
                "楼梯 residualIssues 每项须有 code 和 summary 或 message")


def check_closeout(doc, issued):
    """与接单器的 recorded 和正式交接匹配，不替专业判断完整性。"""
    require(text(doc.get("summary")), "请填写本版实际交付摘要 summary")
    if issued:
        scope = doc.get("deliveryCompleteness")
        require(scope in ("full", "partial"), "请按本单实际记录 deliveryCompleteness")
        if scope == "partial":
            issues = doc.get("residualIssues")
            require(isinstance(issues, list) and any(text(issue_text(x)) for x in issues),
                    "部分交付须在 residualIssues 中说明实际缺项或未核事项")
        if SKILL == "stair-drawing-conversion":
            stair_index(doc)
        elif not FORMAL_PREVIEW:
            for field in ("reopened", "editable"):
                require(doc.get(field) is None or isinstance(doc[field], bool),
                        field + " 请按实际核查结果填写 true、false 或 null")


def combined_preview(row):
    return (row.get("combined", True) is True
            and row.get("direction", "") in ("combined", "合订", "all", ""))


def windows_path(name):
    """按 Windows 路径比较，不用文件名或摘要猜测不同目录是否为同一项。"""
    name = ntpath.normcase(name)
    if name.startswith(("\\\\?\\", "\\\\.\\")):
        name = name[4:]
        if name.startswith("unc\\"):
            name = "\\\\" + name[4:]
    return "\\".join(part.rstrip(". ") for part in ntpath.normpath(name).split("\\"))


def preview_names(target):
    """只查询本单已核实实物的长短名。回执路径可能来自其他订单、网络或链接，不对其做 I/O。"""
    names = [windows_path(target).split("\\")]
    if isinstance(target, WindowsPath) and re.fullmatch("[a-z]:", names[0][0]):
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(32768)
        local = "\\\\?\\" + "\\".join(names[0])
        for lookup in (kernel.GetLongPathNameW, kernel.GetShortPathNameW):
            lookup.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
            lookup.restype = wintypes.DWORD
            require(0 < lookup(local, buf, len(buf)) < len(buf), "无法核对本单预览的 Windows 长短名")
            names.append(windows_path(buf.value).split("\\"))
    # 任意一级都可以单独缩写，包括订单目录本身和它的上级。
    return tuple(zip(*names, strict=True))


def same_preview(name, outputs, aliases):
    if not isinstance(name, str) or not name or "\x00" in name:
        return False
    # 实打回执有绝对路径、相对订单或相对 outputs 三种写法。网站清单只用后一种。
    for root in (outputs, outputs.parent):
        parts = windows_path(ntpath.join(str(root), name)).split("\\")
        # NTFS 默认数据流与不带后缀的文件相同，其他命名流不属于该预览。
        parts[-1] = parts[-1].removesuffix("::$data")
        if len(parts) == len(aliases) and all(part in choices for part, choices in zip(parts, aliases)):
            return True
    return False


def current_prints(records, pdf, size, outputs):
    """接单器也用 prints 选件。原始记录留在工作区草案，网站只放本版对应的实打回执。"""
    require(isinstance(records, list) and all(isinstance(r, dict) for r in records),
            "核对打印记录格式")
    if not pdf or not records:
        return []
    outputs = outputs.absolute()
    aliases = preview_names(outputs / pdf["file"])
    matched = [r for r in records if same_preview(r.get("file"), outputs, aliases)]
    if not matched:
        return []  # 预览已在 ownerFiles 独立绑定，不补造打印记录。
    require(len(matched) == 1, "同名打印记录不唯一，请保留本版实际对应的一条")
    record = matched[0]
    sources = {k: digest(record[k]) for k in ("source", "sourceDwgSha256") if k in record}
    require(record.get("printed") is True and combined_preview(record)
            and digest(record.get("sha256")) == pdf["sha256"]
            and sources and all(s == pdf["sourceDwgSha256"] for s in sources.values())
            and all(record.get(k, pdf["version"]) == pdf["version"] for k in ("version", "sourceVersion"))
            and record.get("bytes", size) == size
            and ("pageCount" not in pdf or record.get("pageCount", pdf["pageCount"]) == pdf["pageCount"]),
            "同名打印记录与本版预览冲突，请核对实打回执")
    return [dict(record, file=pdf["file"], sha256=pdf["sha256"], **sources)]


def saved_drawing(path):
    """只取本次程序保存的成品指纹。部分合图与整套图用同一规则。"""
    if path.suffix.lower() == ".dwg":
        # 单张、套框后重存或没有标准回执的入口，直接使用本轮保存目标。
        return read_artifact(path.parent, path.name, True, None, "dwg")[0], {}
    require(path.suffix.lower() == ".json", "请选择本次保存回执或实际保存的 DWG")
    record = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(record, dict), "无法读取本次成图记录")
    if "整套图" in record or "已出分项" in record:
        # 框架的已出分项还含独立底图、原生留存图等，不能取列表第一项。
        items = list(record.get("整套图", []))
        items.extend(r for r in record.get("已出分项", [])
                     if r.get("成果阶段") in ("平法接入", "梁文字格式", "梁标注避让")
                     and str(r.get("实际画法", "")).startswith("部分合图"))
        hashes = {digest(r.get("SHA256")) for r in items
                  if str(r.get("文件", "")).lower().endswith(".dwg")}
        require(len(hashes) == 1, "回执未指明唯一合图，请核本次实际保存目标")
        return hashes.pop(), record
    if "DWG摘要" in record:
        require(record.get("出图状态") == "已生成DWG", "请使用本版组图回读")
        return digest(record["DWG摘要"]), record
    return digest(record.get("drawingSHA256")), record


def bind(doc, outputs, saved=None):
    """从本轮保存及实打记录核对显式选择，保留各专业原有字段。"""
    require(isinstance(doc, dict), "需要图纸清单对象")
    version, issued, rows = (doc.get(k) for k in ("latestVersion", "formalIssued", "ownerFiles"))
    require(isinstance(version, str) and re.fullmatch(r"v[1-9][0-9]{0,8}", version),
            "latestVersion 应为 v1、v2 等实际版本")
    result = website_status(doc, issued)
    check_closeout(doc, issued)
    require(isinstance(rows, list) and 1 <= len(rows) <= 2, "逐件登记本版已有图纸和预览")
    if saved is not None:
        require(saved.resolve(strict=True).is_relative_to(outputs.resolve(strict=True).parent),
                "本轮保存记录必须在本单目录内")
    saved_sha, receipt = saved_drawing(saved) if saved is not None else (None, {})
    selected = {}
    preview_size = None
    for row in rows:
        role = row.get("role") if isinstance(row, dict) else None
        require(isinstance(role, str) and role in EXT and role not in selected,
                "同一角色只能指定一个文件。不同图幅先按专业流程合图")
        for field in ("version", "sourceVersion"):
            require(row.get(field, version) == version, "明细与本版不一致")
        name = row.get("file")
        # 框架、砖混的签发主图可另配本人目录中的未签发预览。其他专业不能借此跳过签发核对。
        owner_preview = (not FORMAL_PREVIEW and role == "bw_preview_pdf"
                         and row.get("formalIssued") is False and str(name).startswith("owner/"))
        sha, size = read_artifact(outputs, name, issued and not owner_preview, version, role)
        if role == "bw_preview_pdf":
            preview_size = size
        expected = saved_sha if role == "dwg" else None
        require(not expected or sha == expected, "所选 DWG 与本轮程序保存的主图不一致")
        require(digest(row.get("sha256", expected)) == sha and row.get("bytes", size) == size,
                "实物与保存或实打记录不符")
        selected[role] = dict(row, sha256=sha, version=version)
    dwg, pdf = selected.get("dwg"), selected.get("bw_preview_pdf")
    require(not saved_sha or dwg, "已指定主图，须有对应的 dwg 取件项")
    if pdf:
        source = digest(pdf.get("sourceDwgSha256"))
        require(not dwg or source == dwg["sha256"], "合订预览不是从指定主图实打")
        require(digest(pdf.get("source", source)) == source, "预览记录中的两处来源冲突")
        pdf["sourceDwgSha256"] = source
        require(pdf.get("printed", True) is True and combined_preview(pdf),
                "不得把未打印或未合订的文件报作预览")
    if "prints" in doc:
        result["prints"] = current_prints(doc["prints"], pdf, preview_size, outputs)
    evidence = [(doc, issued), (dwg, issued)]
    if pdf:
        # 仅签主图时，明细可以单独声明预览未签发，不从主图推定预览状态。
        pdf_issued = issued if not issued or FORMAL_PREVIEW else pdf.get("formalIssued")
        if pdf_issued is not None:
            require(isinstance(pdf_issued, bool), "请核对预览签发状态")
            evidence.extend((record, pdf_issued) for record in (pdf, *result.get("prints", [])))
    # 独立复读时清单须能证明恢复批次所用的 PDF，不能只依赖 build 时的外部文件。
    recovery_states = []
    signed_pdf = False
    for record, status in evidence:
        if record:
            restored, pinned = check_issuance(record, status, dwg, pdf)
            recovery_states.extend(restored)
            signed_pdf |= pinned
    if receipt:
        restored, pinned = check_issuance(receipt, issued, dwg, pdf)
        if not pinned:
            recovery_states.extend(restored)
    if pdf and FORMAL_PREVIEW and recovery_states and not signed_pdf:
        bind_recovered_preview(result, receipt, recovery_states, pdf)
    check_versions(outputs, version, dwg, pdf, issued)
    result["ownerFiles"] = list(selected.values())
    # 正式签发读取 sha256，本人取件优先读取 dwgSha256，两者必须指向同一文件。
    for field, item in (("sha256", dwg), ("dwgSha256", dwg), ("previewSha256", pdf)):
        if field in doc:
            require(item and digest(doc[field]) == item["sha256"], field + " 与本版实物冲突")
        if item:
            result[field] = item["sha256"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    build = actions.add_parser("build", help="从本版草案生成新清单，不覆盖旧文件")
    build.add_argument("outputs", type=Path)
    build.add_argument("draft", type=Path)
    build.add_argument("target", type=Path)
    check = actions.add_parser("check", help="从交付目录独立复读清单和实物")
    check.add_argument("outputs", type=Path)
    check.add_argument("--draft", type=Path, help="与本次登记前的原草案交叉核对，识别旧清单漏掉的记录")
    for command in (build, check):
        command.add_argument("--saved", type=Path, help="本轮最终保存记录或实际 DWG 文件")
    args = parser.parse_args()
    path = args.draft if args.action == "build" else args.outputs / "delivery.json"
    order = args.outputs.resolve(strict=True).parent
    require(path.resolve(strict=True).is_relative_to(order), "请使用本单目录内的清单")
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    verified = bind(doc, args.outputs.absolute(), args.saved)
    if args.action == "build":
        require(args.saved or "dwgSha256" not in verified, "有主图时请用 --saved 指定本轮保存依据")
        require(args.target.resolve().is_relative_to(order), "请将新清单写入本单目录")
        data = json.dumps(verified, ensure_ascii=False, indent=2, allow_nan=False)
        with args.target.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(data + "\n")
    else:
        require(doc.get("prints") == verified.get("prints"), "清单包含未登记的打印记录，请从工作区重新生成")
        require(doc.get("releaseState") == verified.get("releaseState"), "请将专业审查状态与网站签发状态分开登记")
        require(doc == verified, "落盘清单缺少本版绑定或摘要未规范化")
        if args.draft:
            require(args.draft.resolve(strict=True).is_relative_to(order) and not args.draft.samefile(path),
                    "请使用本单工作区的原始草案，不能用待核清单代替")
            original = json.loads(args.draft.read_text(encoding="utf-8-sig"))
            require(bind(original, args.outputs.absolute(), args.saved) == doc,
                    "原始草案与落盘清单不一致，请核实本次选件和回执")


if __name__ == "__main__":
    main()
