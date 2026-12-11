"""Public, deterministic edit-quality checks. No clip-selection logic."""
from .captions_area import check_caption_safe_area
from .chapters import check_chapters
from .check import format_report, run_checks, write_report
from .coverage import check_must_include
from .delivery import check_duration_cap, check_frame1_not_black, stream_max_duration
from .director import check_director_score
from .features import check_required_features, collect_applied_features
from .loop import check_loop, check_loop_audio, check_loop_video
from .media import check_media, output_join_times
from .objective import (
    check_av_offset,
    check_black_frozen,
    check_clipped_audio,
    check_duration,
    check_loudness,
)
from .pacing_checks import check_dead_air, check_first_speech
from .parity import check_parity, format_parity_report
from .ramps import check_speed_ramps, extract_ramp_steps
from .refine import feedback_from_result, refine_until_pass
from .seams import check_seams, format_seams_markdown, lf_352_boundary_spec, snap_cuts
from .sources import check_source_preference, classify_source
from .speech import (
    check_speech_boundaries,
    check_turn_completeness,
    coverage_ranges_from_cuts,
    cut_points_from_cuts,
)
from .sync import tape_audit, verify_sync

__all__ = [
    "check_av_offset",
    "check_black_frozen",
    "check_caption_safe_area",
    "check_chapters",
    "check_clipped_audio",
    "check_dead_air",
    "check_director_score",
    "check_duration",
    "check_duration_cap",
    "check_first_speech",
    "check_frame1_not_black",
    "check_loop",
    "check_loop_audio",
    "check_loop_video",
    "check_loudness",
    "check_media",
    "check_must_include",
    "check_parity",
    "check_required_features",
    "check_seams",
    "check_source_preference",
    "check_speech_boundaries",
    "check_speed_ramps",
    "check_turn_completeness",
    "classify_source",
    "collect_applied_features",
    "coverage_ranges_from_cuts",
    "cut_points_from_cuts",
    "extract_ramp_steps",
    "feedback_from_result",
    "format_parity_report",
    "format_report",
    "refine_until_pass",
    "tape_audit",
    "verify_sync",
    "format_seams_markdown",
    "lf_352_boundary_spec",
    "output_join_times",
    "run_checks",
    "snap_cuts",
    "stream_max_duration",
    "write_report",
]
