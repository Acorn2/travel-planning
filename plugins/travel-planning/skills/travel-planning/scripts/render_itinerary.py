#!/usr/bin/env python3
"""Render a self-contained travel notebook."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import argparse
import json

import execution_log
import research_evidence
import xhs_comment_contract

from lib.render_common import (
    DUPLICATE_MEAL_SUMMARY_FIELDS, FRONTEND_ASSET_ROOT, LEGACY_CHECKPOINT_PLACEHOLDERS,
    MAX_VISUAL_BYTES, PROVIDER_DISPLAY_NAMES, TYPES, VISUAL_MIME_TYPES, WEATHER_ICONS,
    actionable_reservation, amap_nearby_restaurant_action, amap_restaurant_actions,
    approximate_minutes, compact_date_range, dining_fallback_text, esc, first_event_visual,
    food_walk_lines, has_reusable_image_credit, is_amap_restaurant_action, is_routine_event,
    load_frontend_asset, load_visual_manifest, merge_actions, prepare_artwork,
    provider_display_name, render_actions, render_admission_panel, render_booking_tasks,
    render_checkpoints, render_community_refs, render_cost_items, render_event_images, render_facts,
    render_list, render_meal_candidates, render_restaurant_candidate, render_restaurant_route_leg,
    render_route_handoff, render_visual, render_weather_badge, render_wechat_action,
    transport_mode_display_name, traveler_status,
)
from lib.render_html import build
from lib.render_sections import (
    area_meal_facts, day_focus_items, day_highlights, lodging_area_facts, notebook_day_link,
    overview_fact, overview_location, preparation_sort_key, render_day, render_day_postcard,
    render_event, render_handbook_overview, render_inventory_refs, render_notebook_route,
    render_overview, render_overview_event, render_portable_guide, render_preparation,
    render_route_overview, render_trip_focus, traveler_time, visual_for_day, visual_for_event,
)
from lib.render_validation import (
    iso_date, normalized_place_text, parse_coordinates, point_distance_meters,
    validate_action_links, validate_data, validate_embedded_meal, validate_food_walk,
    validate_inventory_research, validate_restaurant_research_integrity,
)

# Compatibility names from the original standalone renderer.
EVIDENCE_SPEC = research_evidence.__spec__
EXECUTION_SPEC = execution_log.__spec__
COMMENT_SPEC = xhs_comment_contract.__spec__


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--visuals", type=Path, help="可选的本地视觉素材清单；图片会内联进单文件 HTML")
    parser.add_argument("--workspace", type=Path, help="可选执行计时工作区；默认从输入路径寻找")
    args = parser.parse_args()
    workspace = args.workspace or execution_log.infer_workspace(args.input)
    with execution_log.measured(workspace, "rendering", "render"):
        data = json.loads(args.input.read_text(encoding="utf-8"))
        visuals = load_visual_manifest(args.visuals) if args.visuals else None
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(build(data, visuals, workspace), encoding="utf-8")
    print(f"已生成：{args.output}")


if __name__ == "__main__":
    main()
