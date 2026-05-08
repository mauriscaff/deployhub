import difflib


def build_drift_report(
    desired_files: dict[str, bytes | str],
    live_files: dict[str, bytes | str],
) -> dict:
    changed: list[dict] = []
    added: list[str] = []
    removed: list[str] = []

    desired_paths = set(desired_files)
    live_paths = set(live_files)
    for path in sorted(desired_paths - live_paths):
        added.append(path)
    for path in sorted(live_paths - desired_paths):
        removed.append(path)
    for path in sorted(desired_paths & live_paths):
        desired_text = _to_text(desired_files[path])
        live_text = _to_text(live_files[path])
        if desired_text == live_text:
            continue
        diff = list(
            difflib.unified_diff(
                live_text.splitlines(),
                desired_text.splitlines(),
                fromfile=f"live/{path}",
                tofile=f"desired/{path}",
                lineterm="",
                n=3,
            )
        )
        changed.append({"path": path, "diff": diff[:120]})

    return {
        "status": "synced" if not added and not removed and not changed else "drifted",
        "added": added,
        "removed": removed,
        "changed": changed,
    }


def _to_text(content: bytes | str) -> str:
    if isinstance(content, bytes):
        return content.decode("utf-8", errors="ignore")
    return content
