"""Private report diagnostics and bounded retries; no GPU imports needed."""
from pathlib import Path


ERROR_MESSAGES = {
    "gpu_memory": "Qwen3-VL ran out of GPU memory. Finish other GPU jobs and retry the report. If it repeats, share material_report.log with support.",
    "system_memory": "The report worker was killed, possibly because Pod RAM ran out. Check the Pod memory and material_report.log before retrying.",
    "model_missing": "Qwen3-VL model files are missing or incomplete. Run bash setup_vl.sh on the Pod, then refresh the report.",
    "runtime_dependency": "The Qwen3-VL report environment could not load a required package. Run bash setup_vl.sh and check material_report.log if it fails.",
    "gpu_unsupported": "Qwen3-VL needs an available NVIDIA GPU with BF16 support. Check the Pod GPU before retrying.",
    "invalid_response": "Qwen3-VL returned an invalid report after two attempts. Refresh the automatic report to try again; completed observations are saved.",
    "worker_failed": "Qwen3-VL stopped unexpectedly. Check material_report.log on the Pod; generated designs are saved.",
}


class ReportError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(ERROR_MESSAGES[code])


def error_code(exc):
    if isinstance(exc, ReportError):
        return exc.code
    # Only these fixed messages reach the website, never exception text or paths.
    message = str(exc).lower()
    if "out of memory" in message and ("cuda" in message or "gpu" in message):
        return "gpu_memory"
    if isinstance(exc, (ImportError, ModuleNotFoundError)):
        return "runtime_dependency"
    return "worker_failed"


def validated_reply(generate, parse, prompt, project, name):
    """Retry invalid observations once, without relaxing numerical validation."""
    last_error = ""
    for attempt in (1, 2):
        instruction = prompt
        if attempt == 2:
            instruction += ("\nYour previous response did not pass the required JSON schema. "
                            f"Validation issue: {last_error[:240]}. "
                            "Recheck the images and return one complete JSON object with the exact keys, "
                            "allowed values and numeric constraints above. No markdown or explanation.")
        reply = generate(instruction)
        # Raw output stays private and is excluded from all published archives/routes.
        target = Path(project) / "state" / f"{Path(name).stem}_attempt_{attempt}.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(reply, encoding="utf-8")
        try:
            return parse(reply)
        except ValueError as exc:
            last_error = str(exc)
            print(f"{name}: response {attempt} failed validation: {exc}", flush=True)
            if attempt == 2:
                raise ReportError("invalid_response") from exc
