from __future__ import annotations

from pathlib import Path

from app.analysis_job import AnalysisJob, Decision
from app.html_package import analyze_package

DEPENDENCY_OPTIONS = ["纳入 SFS 范围", "排除出 SFS 范围", "待确认"]


def run_static_analysis(job: AnalysisJob, version_dir: Path, entry: str) -> None:
    """Run the static phases for one imported HTML version and record findings and decisions on the job.

    Only facts from the file-level analysis are produced here. Element-level recognition needs a rendered DOM
    and is not part of this runner.
    """
    job.start_phase("准备输入", f"入口 {entry}")
    try:
        pkg = analyze_package(version_dir, entry)
    except (ValueError, OSError) as exc:
        job.fail_phase("准备输入", str(exc))
        return
    job.record_finding("准备输入", f"输入类型 {pkg.input_kind}，共 {len(pkg.files)} 个文件")
    job.finish_phase("准备输入")

    job.start_phase("读取 HTML")
    job.record_finding("读取 HTML", f"可复现等级 {pkg.repro.level}")
    job.finish_phase("读取 HTML")

    job.start_phase("识别界面")
    for ref in pkg.repro.missing_refs:
        job.record_finding("识别界面", f"缺失引用：{ref}")
    job.finish_phase("识别界面")

    job.start_phase("形成 SFS 结构")
    for origin in pkg.repro.fetch_calls:
        job.record_finding("形成 SFS 结构", f"网络请求调用：{origin}")
    for origin in pkg.repro.host_api_refs:
        job.record_finding("形成 SFS 结构", f"宿主接口引用：{origin}")
    job.finish_phase("形成 SFS 结构")

    dependent = sorted(set(pkg.repro.fetch_calls) | set(pkg.repro.host_api_refs))
    if dependent:
        job.start_phase("等待决策", "存在外部依赖，需要确认范围")
        for origin in dependent:
            job.request_decision(
                Decision(
                    decision_id=f"scope:{origin}",
                    kind="scope",
                    question=f"文件 {origin} 依赖网络或宿主接口，是否纳入 SFS 范围？",
                    options=DEPENDENCY_OPTIONS,
                )
            )
    else:
        job.start_phase("等待决策", "无需人工确认")
        job.finish_phase("等待决策", "无待确认项")
