from __future__ import annotations


def compare_reprojection_backends(reports: dict) -> dict:
    methods = {}
    comparisons = {}
    for name, report in reports.items():
        methods[name] = dict(report)
        if report.get("status") == "MEASURED":
            methods[name]["fps"] = report["frame_count"] / report["elapsed_seconds"]
    cpu = reports.get("cpu_reference", {})
    if cpu.get("status") == "MEASURED":
        cpu_fps = cpu["frame_count"] / cpu["elapsed_seconds"]
        for name, report in reports.items():
            if name == "cpu_reference" or report.get("status") != "MEASURED":
                continue
            comparisons[f"{name}_vs_cpu"] = {
                "speedup": (report["frame_count"] / report["elapsed_seconds"]) / cpu_fps,
                "mean_absolute_error": report.get("mean_absolute_error"),
            }
    return {
        "schema": "uep.reprojection-benchmark/1",
        "methods": methods,
        "comparisons": comparisons,
        "status": "MEASURED" if comparisons else "PARTIAL",
    }
