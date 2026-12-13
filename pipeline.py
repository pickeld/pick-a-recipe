"""
Shared extraction pipeline used by the web UI and CLI.

Supports two source types:
  - video  : download via yt-dlp → Whisper transcription → Chef
  - webpage: HTTP fetch → Schema.org / HTML extraction → Chef
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Callable, Optional, Protocol

from config import config
from helpers import setup_logger
from image_extractor import extract_dish_image_candidates
from linked_recipe import find_linked_recipe
from transcriber import Transcriber
from uploaders import (
    format_targets,
    get_enabled_targets,
    upload_recipe_to_targets,
)
from url_safety import UnsafeURLError, assert_public_http_url
from video_downloader import VideoDownloader, apply_creator, creator_comments, creator_from_info
from web_recipe_fetcher import is_video_url, fetch_web_recipe, download_image

logger = setup_logger(__name__)


# Asked once the source's length is known and before the costly work:
# gate(kind, seconds) returns None to go on, or a message that fails the job.
# kind is "video" or "page"; seconds is None when unknown (always for a page).
Gate = Callable[[str, "float | None"], "str | None"]


class ProgressReporter(Protocol):
    def is_cancelled(self) -> bool: ...
    def update(self, stage: str, message: str, percent: int, video_title: str | None = None) -> None: ...


@dataclass
class PipelineResult:
    recipe_data: dict | None = None
    image_path: str | None = None
    output_target: str = ""
    llm_tokens_estimate: int = 0
    error: str | None = None
    awaiting_approval: bool = False


@dataclass
class LocalVideo:
    """A video already on disk (an upload, see ui/video_upload.py) instead of a URL."""

    path: str
    vid_id: str
    title: str
    description: str
    # From the upload's ffprobe; None when unknown (an upload stored before
    # the check existed), which transcribes as before.
    has_audio: bool | None = None
    # The sanitized name the file was shared under; display only.
    file_name: str = ""


@dataclass
class PipelineStats:
    llm_tokens_estimate: int = 0

    def add_text(self, text: str) -> None:
        # Rough token estimate (~4 chars per token) for cost tracking
        self.llm_tokens_estimate += max(1, len(text) // 4)


@dataclass
class PreviewWaiter:
    """Slot-free approval handoff: persists the artifact via open_approval_fn
    and emits the preview; the worker thread returns immediately afterwards."""

    job_id: str
    target_label: str
    emit_preview: Callable[[dict], None]
    open_approval_fn: Callable[..., Optional[str]]
    is_cancelled: Callable[[], bool]


def _no_target_result(recipe_data, image_path, stats) -> PipelineResult:
    """Result for the 'nothing enabled in Settings' failure case."""
    return PipelineResult(
        error='No recipe manager is enabled — enable Mealie and/or Tandoor '
              'in Settings',
        recipe_data=recipe_data,
        image_path=image_path,
        llm_tokens_estimate=stats.llm_tokens_estimate,
    )


def _read_segments(path: str) -> list[dict] | None:
    """Timed segments cached beside transcription.txt, or None (absent or unreadable)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


def _video_seconds(transcriber: Transcriber) -> float | None:
    """The video's length in seconds, or None when ffprobe cannot tell."""
    try:
        return transcriber._get_video_duration() or None
    except OSError:
        return None


def _info_seconds(item: dict) -> float | None:
    """The length yt-dlp reports, or None (a live stream, or a site that omits it)."""
    value = item.get("duration")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def run_extraction_pipeline(
    url: str,
    reporter: ProgressReporter,
    *,
    work_dir: str = "/tmp",
    stats: PipelineStats | None = None,
    preview: PreviewWaiter | None = None,
    skip_upload: bool = False,
    local_video: LocalVideo | None = None,
    username: str | None = None,
    gate: Gate | None = None,
) -> PipelineResult:
    """Run the full download → transcribe → recipe pipeline.

    With ``local_video`` the download is skipped and ``url`` is ignored: the
    file was uploaded and already checked (ui/video_upload.py). ``username``
    is the job's owner, whose units setting Mealie and Tandoor get; None for
    the CLI.
    """
    stats = stats or PipelineStats()

    try:
        if local_video is None:
            assert_public_http_url(url)
        config.reload()

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        if local_video is not None:
            url = ""
            description = local_video.description
            title = local_video.title
            reporter.update("info", f"Video: {title}", 15, video_title=title)
            vid_id, video_path = local_video.vid_id, local_video.path
            creator = None  # a shared file names no creator
            comments: list[str] = []
        else:
            reporter.update("info", "Fetching video information...", 10)
            downloader = VideoDownloader(url)
            item = downloader._get_info(with_comments=config.CREATOR_COMMENTS_ENABLED)
            description = item.get("description", "No description available.")
            title = item.get("title", "Untitled")
            creator = creator_from_info(item)
            comments = creator_comments(item)
            if comments:
                stats.add_text("\n".join(comments))
            reporter.update("info", f"Video: {title}", 15, video_title=title)

            if reporter.is_cancelled():
                return PipelineResult(error="cancelled")

            if gate is not None:
                refusal = gate("video", _info_seconds(item))
                if refusal:
                    return PipelineResult(error=refusal)

            reporter.update("download", "Downloading video...", 20)
            vid_id, video_path = downloader._download_video()
            if vid_id is None:
                return PipelineResult(error="Failed to download video")

        dish_dir = os.path.join(work_dir, vid_id)
        reporter.update("download", "Video downloaded successfully", 30)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        transcriber = Transcriber(video_path)
        if gate is not None and local_video is not None:
            refusal = gate("video", _video_seconds(transcriber))
            if refusal:
                return PipelineResult(error=refusal)
        recipe_lang = config.TARGET_LANGUAGE or "source"
        # Off means ignore audio entirely, including a transcription left over
        # from an earlier run. Writing an empty cache here would also stick:
        # turning speech to text back on would keep reusing that empty file.
        # Timed transcript segments, from local Whisper or a provider that
        # returns timestamps: they give each step its start second in the video.
        segments: list[dict] | None = None
        if config.TRANSCRIPTION_MODE == "off":
            reporter.update("transcribe", "Speech to text is off", 50)
            transcription = ""
        elif local_video is not None and local_video.has_audio is False:
            # A silent clip with text overlays: nothing to transcribe, so the
            # recipe comes from the on-screen text, like a link with no speech.
            reporter.update("transcribe", "No audio; reading the on-screen text", 50)
            transcription = ""
        else:
            reporter.update("transcribe", "Transcribing audio...", 35)
            # The transcript stays in the spoken language. Do not key it on
            # the recipe language, and do not read transcription_<lang>.txt:
            # those files were written while Whisper was forced into the
            # recipe language and can contain wrong amounts.
            audio_cache = os.path.join(dish_dir, "transcription.txt")
            segments_cache = os.path.join(dish_dir, "transcription_segments.json")

            if os.path.exists(audio_cache):
                reporter.update("transcribe", "Using cached transcription", 40)
                with open(audio_cache, "r", encoding="utf-8") as f:
                    transcription = f.read()
                segments = _read_segments(segments_cache)
            else:
                try:
                    transcription = transcriber.transcribe()
                except Exception as exc:
                    # A link keeps failing loudly. An uploaded file can carry
                    # an audio track ffmpeg or Whisper cannot read; its video
                    # is still worth reading, so go on without speech.
                    if local_video is None:
                        raise
                    logger.warning("[Pipeline] Could not transcribe the uploaded video: %s", exc)
                    transcription = None
                if transcription is not None:
                    with open(audio_cache, "w", encoding="utf-8") as f:
                        f.write(transcription)
                    segments = getattr(transcriber, "segments", None)
                    if segments is not None:
                        with open(segments_cache, "w", encoding="utf-8") as f:
                            json.dump(segments, f, ensure_ascii=False)
                    elif os.path.exists(segments_cache):
                        os.remove(segments_cache)
            if transcription is None:
                transcription = ""
                reporter.update("transcribe", "Could not read the audio; reading the on-screen text", 50)
            else:
                reporter.update("transcribe", "Audio transcribed", 50)
        stats.add_text(transcription)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        reporter.update("visual", "Extracting on-screen text...", 55)
        visual_text = ""
        visual_cache = os.path.join(dish_dir, f"visual_{recipe_lang}.txt")
        if os.path.exists(visual_cache):
            reporter.update("visual", "Using cached visual text", 60)
            with open(visual_cache, "r", encoding="utf-8") as f:
                visual_text = f.read()
        else:
            try:
                visual_text = transcriber.extract_visual_text()
                with open(visual_cache, "w", encoding="utf-8") as f:
                    f.write(visual_text)
            except Exception as exc:
                reporter.update("visual", f"Warning: Could not extract visual text: {exc}", 60)
        if visual_text:
            stats.add_text(visual_text)
        reporter.update("visual", "Visual text extracted", 65)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        reporter.update("image", "Extracting dish image candidates...", 70)
        image_path = None
        image_candidates: list[str] = []
        best_image_index = 0
        image_cache = os.path.join(dish_dir, "dish.jpg")
        frames_dir = os.path.join(dish_dir, "dish_frames")

        if os.path.exists(frames_dir) and os.path.exists(image_cache):
            reporter.update("image", "Using cached dish images", 75)
            image_path = image_cache
            image_candidates = sorted(
                os.path.join(frames_dir, f)
                for f in os.listdir(frames_dir)
                if f.startswith("dish_candidate_") and f.endswith(".jpg")
            )
        else:
            try:
                result = extract_dish_image_candidates(video_path)
                image_path = result.get("best_image")
                image_candidates = result.get("candidates", [])
                best_image_index = result.get("best_index", 0)
            except Exception as exc:
                reporter.update("image", f"Warning: Could not extract image: {exc}", 75)
        reporter.update("image", "Image candidates extracted", 80)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        # The creator's written recipe, when the description links one: its
        # ingredient amounts win over the transcript's (linked_recipe.py).
        reporter.update("evaluate", "Looking for the creator's written recipe...", 82)
        # A pinned comment links the recipe as often as the description does.
        linked = next(filter(None, (find_linked_recipe(text)
                                    for text in [description, *comments])), None)
        if linked:
            stats.add_text(" ".join(linked["recipeIngredient"] + linked["recipeInstructions"]))

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        reporter.update("evaluate", "Creating recipe with AI...", 85)
        from chef import Chef

        chef = Chef(
            source_url=url,
            description=description,
            transcription=transcription,
            visual_text=visual_text,
            linked_recipe=linked,
            creator_comments=comments,
            segments=segments,
            duration_s=_video_seconds(transcriber) if segments else None,
        )
        recipe_data = chef.create_recipe()
        if not recipe_data:
            return PipelineResult(error="Failed to create recipe", llm_tokens_estimate=stats.llm_tokens_estimate)
        apply_creator(recipe_data, creator)
        if local_video is not None:
            # Marks the recipe's source as an uploaded video (kitchen/library.py).
            recipe_data["uploadedVideo"] = {"fileName": local_video.file_name}
        if linked:
            # The video stays the source and attribution; the page is noted.
            recipe_data["isBasedOn"] = linked["url"]
            # For the library's "Based on" link (kitchen/recipes.py schema_based_on).
            recipe_data["linkedRecipe"] = {"url": linked["url"], "name": linked.get("name") or ""}

        reporter.update("evaluate", "Recipe created successfully", 90)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        if config.CONFIRM_BEFORE_UPLOAD and preview is not None:
            _open_preview_approval(preview, recipe_data, image_path,
                                   image_candidates, best_image_index, reporter)
            return PipelineResult(
                awaiting_approval=True,
                recipe_data=recipe_data,
                image_path=image_path,
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        upload_targets = get_enabled_targets()
        if not upload_targets:
            return _no_target_result(recipe_data, image_path, stats)

        reporter.update('upload',
                        f'Uploading to {format_targets(upload_targets)}...', 95)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled", recipe_data=recipe_data, image_path=image_path,
                                  llm_tokens_estimate=stats.llm_tokens_estimate)

        if skip_upload:
            reporter.update("complete", "Recipe created (upload skipped)", 100)
            return PipelineResult(
                recipe_data=recipe_data,
                image_path=image_path,
                output_target="none",
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        final_target, failures = upload_recipe_to_targets(recipe_data, image_path, username=username)
        if failures and len(failures) == len(upload_targets):
            msgs = "; ".join(f"{t}: {msg}" for t, msg in failures)
            return PipelineResult(error=f"All uploads failed: {msgs}", recipe_data=recipe_data,
                                  image_path=image_path, llm_tokens_estimate=stats.llm_tokens_estimate)

        if failures:
            failed_msgs = "; ".join(f"{t}: {msg}" for t, msg in failures)
            reporter.update(
                "complete",
                f"Uploaded to {final_target}. Failed: {failed_msgs}",
                100,
            )
        else:
            reporter.update("complete", f"Recipe uploaded successfully to {final_target}!", 100)
        return PipelineResult(
            recipe_data=recipe_data,
            image_path=image_path,
            output_target=final_target,
            llm_tokens_estimate=stats.llm_tokens_estimate,
        )

    except Exception as exc:
        return PipelineResult(error=f"Error: {exc}", llm_tokens_estimate=stats.llm_tokens_estimate)


def run_web_recipe_pipeline(
    url: str,
    reporter: ProgressReporter,
    *,
    work_dir: str = "/tmp",
    stats: PipelineStats | None = None,
    preview: PreviewWaiter | None = None,
    skip_upload: bool = False,
    username: str | None = None,
    gate: Gate | None = None,
) -> PipelineResult:
    """Run the fetch → parse → normalise → upload pipeline for a recipe web page."""
    stats = stats or PipelineStats()

    try:
        assert_public_http_url(url)
        config.reload()

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        if gate is not None:
            refusal = gate("page", None)
            if refusal:
                return PipelineResult(error=refusal)

        reporter.update("info", "Fetching recipe page...", 10)
        web_data = fetch_web_recipe(url)
        title = web_data["title"]
        reporter.update("info", f"Page: {title}", 20, video_title=title)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        reporter.update("visual", "Extracting recipe content...", 35)
        page_text = web_data.get("page_text", "")
        structured = web_data.get("structured")
        stats.add_text(page_text)
        reporter.update("visual", "Recipe content extracted", 50)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        reporter.update("image", "Downloading recipe image...", 60)
        image_path: str | None = None
        image_url = web_data.get("image_url")
        if image_url:
            import hashlib
            url_hash = hashlib.md5(url.encode()).hexdigest()[:16]
            img_dir = os.path.join(work_dir, f"web_{url_hash}")
            image_path = download_image(image_url, img_dir)
        reporter.update("image", "Image ready" if image_path else "No image found", 65)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        reporter.update("evaluate", "Normalising recipe with AI...", 70)
        from chef import Chef

        chef = Chef(
            source_url=url,
            description=web_data.get("description", ""),
            transcription="",
        )
        recipe_data = chef.create_recipe_from_web_content(
            page_text=page_text,
            structured_data=structured,
            source_url=url,
        )
        if not recipe_data:
            return PipelineResult(
                error="Failed to normalise recipe",
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        reporter.update("evaluate", "Recipe normalised successfully", 85)

        if reporter.is_cancelled():
            return PipelineResult(error="cancelled")

        # Reuse the same preview / upload logic from the video pipeline
        if config.CONFIRM_BEFORE_UPLOAD and preview is not None:
            _open_preview_approval(
                preview, recipe_data, image_path, [], 0, reporter
            )
            return PipelineResult(
                awaiting_approval=True,
                recipe_data=recipe_data,
                image_path=image_path,
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        upload_targets = get_enabled_targets()
        if not upload_targets:
            return _no_target_result(recipe_data, image_path, stats)

        reporter.update("upload",
                        f"Uploading to {format_targets(upload_targets)}...", 92)

        if reporter.is_cancelled():
            return PipelineResult(
                error="cancelled",
                recipe_data=recipe_data,
                image_path=image_path,
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        if skip_upload:
            reporter.update("complete", "Recipe created (upload skipped)", 100)
            return PipelineResult(
                recipe_data=recipe_data,
                image_path=image_path,
                output_target="none",
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        final_target, failures = upload_recipe_to_targets(recipe_data, image_path, username=username)
        if failures and len(failures) == len(upload_targets):
            msgs = "; ".join(f"{t}: {msg}" for t, msg in failures)
            return PipelineResult(
                error=f"All uploads failed: {msgs}",
                recipe_data=recipe_data,
                image_path=image_path,
                llm_tokens_estimate=stats.llm_tokens_estimate,
            )

        if failures:
            failed_msgs = "; ".join(f"{t}: {msg}" for t, msg in failures)
            reporter.update(
                "complete",
                f"Uploaded to {final_target}. Failed: {failed_msgs}",
                100,
            )
        else:
            reporter.update(
                "complete", f"Recipe uploaded successfully to {final_target}!", 100
            )

        return PipelineResult(
            recipe_data=recipe_data,
            image_path=image_path,
            output_target=final_target,
            llm_tokens_estimate=stats.llm_tokens_estimate,
        )

    except Exception as exc:
        return PipelineResult(
            error=f"Error: {exc}", llm_tokens_estimate=stats.llm_tokens_estimate
        )


def run_url_pipeline(
    url: str,
    reporter: ProgressReporter,
    *,
    work_dir: str = "/tmp",
    stats: PipelineStats | None = None,
    preview: PreviewWaiter | None = None,
    skip_upload: bool = False,
    username: str | None = None,
    gate: Gate | None = None,
) -> PipelineResult:
    """Auto-detect URL type and route to the appropriate pipeline."""
    try:
        assert_public_http_url(url)
    except UnsafeURLError as exc:
        return PipelineResult(error=f"Error: {exc}")
    if is_video_url(url):
        return run_extraction_pipeline(
            url,
            reporter,
            work_dir=work_dir,
            stats=stats,
            preview=preview,
            skip_upload=skip_upload,
            username=username,
            gate=gate,
        )
    return run_web_recipe_pipeline(
        url,
        reporter,
        work_dir=work_dir,
        stats=stats,
        preview=preview,
        skip_upload=skip_upload,
        username=username,
        gate=gate,
    )


def _open_preview_approval(
    preview: PreviewWaiter,
    recipe_data: dict,
    image_path: str | None,
    image_candidates: list,
    best_image_index: int,
    reporter: ProgressReporter,
) -> str:
    """Park the job for human approval and emit the preview payload.

    Non-blocking by design: the artifact is persisted (JobManager.open_approval)
    and the preview emitted; the worker thread returns right after. The
    upload itself happens later in a fresh 'upload'-phase worker once the
    user approves.
    """
    reporter.update("preview", "Waiting for your confirmation...", 90)

    image_data = None
    if image_path and os.path.exists(image_path):
        with open(image_path, "rb") as f:
            image_data = base64.b64encode(f.read()).decode("utf-8")

    candidate_images_data = []
    for idx, candidate_path in enumerate(image_candidates):
        if os.path.exists(candidate_path):
            with open(candidate_path, "rb") as f:
                candidate_images_data.append({
                    "index": idx,
                    "data": base64.b64encode(f.read()).decode("utf-8"),
                    "path": candidate_path,
                    "is_best": idx == best_image_index,
                })

    display_target = preview.target_label

    upload_id = preview.open_approval_fn(
        job_id=preview.job_id,
        recipe_data=recipe_data,
        image_path=image_path,
        image_candidates=image_candidates,
        output_target=display_target,
        best_image_index=best_image_index,
    )

    preview.emit_preview({
        "job_id": preview.job_id,
        "upload_id": upload_id,
        "recipe": recipe_data,
        "image_data": image_data,
        "candidate_images": candidate_images_data,
        "best_image_index": best_image_index,
        "output_target": display_target,
    })
    return upload_id
