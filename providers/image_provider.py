"""即梦 CLI 封装：通过 dreamina.exe 调用即梦图生图接口。
    
支持两种模式：
- run_sync：可中断同步（submit + 轮询，每轮检查 cancel_flag）
- submit + query：异步分离（--poll=0 + 独立轮询）
    
视频模式额外支持：
- multimodal2video：图+视频 → 新视频（原视频 ≥2s）
- image2video：图 → 新视频（原视频 <2s，不传参考视频）
- ffmpeg/ffprobe：抽关键帧 + 检测时长
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path
from shutil import which
    
from config_manager import BASE_DIR, RESOURCE_DIR
    
    
def find_dreamina(cli_path: str = "auto") -> str | None:
    """探测 dreamina.exe 路径。

    优先级：手动指定 > BASE/bin > RESOURCE/bin > ~/bin > 系统 PATH
    """
    if cli_path and cli_path != "auto":
        if os.path.isfile(cli_path):
            return cli_path
    candidates = [
        BASE_DIR / "bin" / "dreamina.exe",
        RESOURCE_DIR / "bin" / "dreamina.exe",
        Path.home() / "bin" / "dreamina.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    found = which("dreamina") or which("dreamina.exe")
    return found
    
    
def _run_dreamina(args: list, timeout: int = 300) -> dict:
    """执行 dreamina 命令（数组形式，不 shell=True），返回解析后的 JSON dict。"""
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="ignore",
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return {"gen_status": "fail", "fail_reason": "CLI 超时"}
    except FileNotFoundError:
        return {"gen_status": "fail", "fail_reason": "dreamina.exe 未找到"}
    except Exception as e:
        return {"gen_status": "fail", "fail_reason": f"CLI 异常: {e}"}
    
    return _parse_output(result.stdout or "", result.stderr or "")
    
    
def _parse_output(stdout: str, stderr: str = "") -> dict:
    """解析 dreamina CLI 的 stdout JSON。"""
    # 先尝试直接 JSON 解析
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        pass
    # 回退：从输出里提取 JSON 对象
    m = re.search(r"\{.*\}", stdout, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return {
        "gen_status": "fail",
        "fail_reason": f"输出解析失败: {(stdout or stderr)[:200]}",
    }
    
    
def login(cli_path: str = "auto") -> dict:
    """引导用户登录即梦账号（登录是交互式的，需在终端执行）。"""
    exe = find_dreamina(cli_path)
    if not exe:
        return {"success": False, "error": "dreamina.exe 未找到，请在设置面板配置 cli_path"}
    return {"success": True, "exe": exe, "message": "请在终端运行: {exe} login".format(exe=exe)}
    
    
def submit(
    image_path: str,
    prompt: str,
    ratio: str = "1:1",
    cli_path: str = "auto",
    model_version: str = "5.0",
    resolution_type: str = "2k",
) -> dict:
    """异步提交图生图任务（--poll=0），立即返回 submit_id。

    返回即梦 JSON：{gen_status, submit_id, fail_reason, ...}
    """
    exe = find_dreamina(cli_path)
    if not exe:
        return {"gen_status": "fail", "fail_reason": "dreamina.exe 未找到"}
    args = [
        exe, "image2image",
        f"--images={image_path}",
        f"--prompt={prompt}",
        f"--ratio={ratio}",
    ]
    if model_version:
        args.append(f"--model_version={model_version}")
    if resolution_type:
        args.append(f"--resolution_type={resolution_type}")
    args.append("--poll=0")
    return _run_dreamina(args, timeout=60)
    
    
def query(submit_id: str, cli_path: str = "auto") -> dict:
    """轮询任务结果，返回 {gen_status, result_json, fail_reason}。"""
    exe = find_dreamina(cli_path)
    if not exe:
        return {"gen_status": "fail", "fail_reason": "dreamina.exe 未找到"}
    args = [exe, "query_result", f"--submit_id={submit_id}"]
    return _run_dreamina(args, timeout=120)
    
    
def run_sync(
    image_path: str,
    prompt: str,
    ratio: str = "1:1",
    cli_path: str = "auto",
    timeout: int = 300,
    cancel_flag=None,
    model_version: str = "5.0",
    resolution_type: str = "2k",
) -> dict:
    """可中断同步图生图：submit 提交 + 轮询 query 结果。

    cancel_flag: callable，返回 bool。返回 True 时立即停止轮询。
    每轮轮询检查一次，确保停止响应及时。
    """
    exe = find_dreamina(cli_path)
    if not exe:
        return {"gen_status": "fail", "fail_reason": "dreamina.exe 未找到"}
    
    # 1. 提交任务（--poll=0，立即返回 submit_id）
    submit_args = [
        exe, "image2image",
        f"--images={image_path}",
        f"--prompt={prompt}",
        f"--ratio={ratio}",
        "--poll=0",
    ]
    if model_version:
        submit_args.append(f"--model_version={model_version}")
    if resolution_type:
        submit_args.append(f"--resolution_type={resolution_type}")
    submit_result = _run_dreamina(submit_args, timeout=60)
    submit_id = submit_result.get("submit_id")
    if not submit_id:
        return submit_result  # 提交失败，直接返回
    
    # 2. 轮询结果
    start = time.time()
    poll_interval = 5  # 每 5 秒轮询一次
    while time.time() - start < timeout:
        if cancel_flag and cancel_flag():
            return {"gen_status": "fail", "fail_reason": "已停止"}
    
        query_args = [exe, "query_result", f"--submit_id={submit_id}"]
        qr = _run_dreamina(query_args, timeout=30)
        status = qr.get("gen_status", "")
    
        if status == "success":
            return qr
        if status in ("fail", "error"):
            return qr
    
        time.sleep(poll_interval)
    
    return {"gen_status": "fail", "fail_reason": f"轮询超时（{timeout}s）"}
    
    
def list_remote(cli_path: str = "auto", limit: int = 100) -> dict:
    """查远端任务列表（崩溃恢复用）。"""
    exe = find_dreamina(cli_path)
    if not exe:
        return {"tasks": [], "error": "dreamina.exe 未找到"}
    args = [exe, "list_task", f"--limit={limit}"]
    return _run_dreamina(args, timeout=60)
    
    
def credit(cli_path: str = "auto") -> dict:
    """查积分余额。"""
    exe = find_dreamina(cli_path)
    if not exe:
        return {"total_credit": 0, "error": "dreamina.exe 未找到"}
    args = [exe, "user_credit"]
    return _run_dreamina(args, timeout=30)
    
    
def extract_image_url(result: dict) -> str | None:
    """从即梦返回结果提取图片 URL。"""
    rj = result.get("result_json") or {}
    images = rj.get("images") or []
    if images and isinstance(images, list):
        return images[0].get("image_url")
    return None
    
    
# ==================== 视频模式扩展 ====================
    
def _find_ffprobe() -> str | None:
    """探测 ffprobe.exe 路径，优先 BASE/bin。"""
    candidates = [
        BASE_DIR / "bin" / "ffprobe.exe",
        RESOURCE_DIR / "bin" / "ffprobe.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return which("ffprobe") or which("ffprobe.exe")
    
    
def _find_ffmpeg() -> str | None:
    """探测 ffmpeg.exe 路径，优先 BASE/bin。"""
    candidates = [
        BASE_DIR / "bin" / "ffmpeg.exe",
        RESOURCE_DIR / "bin" / "ffmpeg.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return which("ffmpeg") or which("ffmpeg.exe")
    
    
def get_video_duration(video_path: str) -> float:
    """用 ffprobe 获取视频时长（秒），失败返回 0。"""
    exe = _find_ffprobe()
    if not exe:
        return 0.0
    try:
        result = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", video_path],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="ignore", stdin=subprocess.DEVNULL,
        )
        return float((result.stdout or "0").strip() or 0)
    except Exception:
        return 0.0
    
    
def extract_keyframe(video_path: str, output_path: str) -> bool:
    """用 ffmpeg 抽视频中间帧，成功返回 True。"""
    exe = _find_ffmpeg()
    if not exe:
        return False
    duration = get_video_duration(video_path)
    mid = duration / 2 if duration > 0 else 1.0
    try:
        result = subprocess.run(
            [exe, "-ss", f"{mid:.2f}", "-i", video_path,
             "-frames:v", "1", "-q:v", "2", "-y", output_path],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="ignore", stdin=subprocess.DEVNULL,
        )
        return os.path.isfile(output_path)
    except Exception:
        return False
    
    
def submit_multimodal2video(
    image_path: str,
    video_path: str,
    prompt: str,
    cli_path: str = "auto",
    model_version: str = "seedance2.0fast_vip",
    duration: int = 5,
    ratio: str = "9:16",
    video_resolution: str = "1080p",
) -> dict:
    """异步提交 multimodal2video 任务（图+视频 → 新视频），--poll=0 立即返回 submit_id。"""
    exe = find_dreamina(cli_path)
    if not exe:
        return {"gen_status": "fail", "fail_reason": "dreamina.exe 未找到"}
    args = [
        exe, "multimodal2video",
        f"--image={image_path}",
        f"--video={video_path}",
        f"--prompt={prompt}",
        f"--model_version={model_version}",
        f"--duration={duration}",
        f"--ratio={ratio}",
        f"--video_resolution={video_resolution}",
        "--poll=0",
    ]
    return _run_dreamina(args, timeout=60)
    
    
def submit_image2video(
    image_path: str,
    prompt: str,
    cli_path: str = "auto",
    model_version: str = "seedance2.0fast_vip",
    duration: int = 5,
    ratio: str = "9:16",
) -> dict:
    """异步提交 image2video 任务（图 → 新视频，无参考视频），--poll=0 立即返回 submit_id。"""
    exe = find_dreamina(cli_path)
    if not exe:
        return {"gen_status": "fail", "fail_reason": "dreamina.exe 未找到"}
    args = [
        exe, "image2video",
        f"--image={image_path}",
        f"--prompt={prompt}",
        f"--model_version={model_version}",
        f"--duration={duration}",
        f"--ratio={ratio}",
        "--poll=0",
    ]
    return _run_dreamina(args, timeout=60)
    
    
def extract_video_url(result: dict) -> str | None:
    """从即梦返回结果提取视频 URL。"""
    rj = result.get("result_json") or {}
    videos = rj.get("videos") or rj.get("video") or []
    if videos and isinstance(videos, list):
        return videos[0].get("video_url") or videos[0].get("url")
    if isinstance(videos, dict):
        return videos.get("video_url") or videos.get("url")
    return None
    