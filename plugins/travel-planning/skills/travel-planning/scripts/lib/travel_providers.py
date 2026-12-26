"""Query transport and lodging suppliers and bind their snapshots."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import execution_log
from research_workspace import (
    INVENTORY_PRODUCTS_BY_DOMAIN, WorkspaceError, read_json as read_workspace_json,
)
from source_adapters import AdapterError

from .source_common import TRANSPORT_COVERAGE_SORTS, TRANSPORT_SORT_LABELS, checked_at


def provider_query(
    args: argparse.Namespace,
    provider_id: str,
    product_type: str,
    tool: str,
    arguments: dict[str, Any],
    query: dict[str, Any], *, adapter, run_query, store_source_snapshot) -> dict[str, Any]:
    workspace = getattr(args, "workspace", None)
    task_id = getattr(args, "task_id", None)
    if bool(workspace) != bool(task_id):
        raise AdapterError("invalid_response", "--workspace 和 --task-id 必须同时提供")
    if workspace:
        root = execution_log.workspace_root(workspace)
        assignment_path = root / "assignments" / f"{execution_log.identifier(task_id)}.json"
        if not assignment_path.is_file():
            raise AdapterError("workspace_error", "报价查询的任务尚未分配，未请求供应商")
        assignment = read_workspace_json(assignment_path)
        if product_type not in INVENTORY_PRODUCTS_BY_DOMAIN.get(assignment.get("domain"), set()):
            raise AdapterError("workspace_error", "此任务领域不接收该产品快照，未请求供应商")
    source_id = {"fliggy_flyai": "flyai", "variflight_aviation": "variflight-aviation",
                 "variflight_tripmatch": "variflight-tripmatch"}[provider_id]
    snapshot = run_query(args, tool, {"provider": provider_id, "product_type": product_type,
        "arguments": arguments, "query": query, "limit": getattr(args, "limit", None)},
        lambda: adapter(provider_id).query(product_type=product_type, tool=tool, arguments=arguments,
            query=query, timeout=args.timeout, limit=getattr(args, "limit", None)), source_id, prove_health=True)
    if workspace and task_id:
        try:
            store_source_snapshot(Path(workspace), task_id, snapshot)
        except WorkspaceError as error:
            raise AdapterError("workspace_error", f"无法写入研究 workspace：{error}") from error
    return snapshot


def flyai_flight(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    values = {
        "origin": args.origin,
        "destination": args.destination,
        "dep_date": args.date,
        "back_date": args.return_date,
        "journey_type": args.journey_type,
        "seat_class_name": args.seat_class,
        "max_price": args.max_price,
        "sort_type": args.sort_type,
    }
    return provider_query(args, "fliggy_flyai", "flight", "search-flight", values, values)


def provider_coverage_query(
    args: argparse.Namespace,
    handler: Any,
    product_type: str,
) -> dict[str, Any]:
    """Run the standard feasibility-first sort coverage and persist every snapshot."""
    snapshots = []
    executions = []
    dimensions = getattr(args, "dimension", None)
    selected_sorts = set(TRANSPORT_COVERAGE_SORTS) if not dimensions else set().union(*(
        {"time": {6, 7, 4}, "price": {3}, "recommendation": {2}}[dimension] for dimension in dimensions))
    sorts = [value for value in TRANSPORT_COVERAGE_SORTS if value in selected_sorts]
    for sort_type in sorts:
        query_args = argparse.Namespace(**vars(args))
        query_args.sort_type = sort_type
        snapshots.append(handler(query_args))
        if getattr(query_args, "_execution", None):
            executions.append({"sort_type": sort_type, **query_args._execution})
    return {
        "schema_version": "travel-source-snapshot-batch/v1",
        "status": "platform_reported",
        "product_type": product_type,
        "coverage": [
            {"sort_type": value, "purpose": TRANSPORT_SORT_LABELS[value]}
            for value in sorts
        ],
        "snapshot_ids": [snapshot["snapshot_id"] for snapshot in snapshots],
        "snapshots": snapshots,
        **({"execution": {"mode": "batch", "queries": executions}} if executions else {}),
        "checked_at": checked_at(),
        "disclaimer": "多排序查询用于覆盖时间与价格边界；结果不代表库存持续有效或已经预订。",
    }


def flyai_flight_coverage(args: argparse.Namespace, *, flyai_flight) -> dict[str, Any]:
    return provider_coverage_query(args, flyai_flight, "flight")


def flyai_train(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    values = {
        "origin": args.origin,
        "destination": args.destination,
        "dep_date": args.date,
        "journey_type": args.journey_type,
        "seat_class_name": args.seat_class,
        "transport_no": args.train_number,
        "max_price": args.max_price,
        "sort_type": args.sort_type,
    }
    return provider_query(args, "fliggy_flyai", "train", "search-train", values, values)


def flyai_train_coverage(args: argparse.Namespace, *, flyai_train) -> dict[str, Any]:
    return provider_coverage_query(args, flyai_train, "train")


def flyai_hotel(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    values = {
        "dest_name": args.destination,
        "key_words": args.keywords,
        "poi_name": args.poi,
        "hotel_types": args.hotel_type,
        "sort": args.sort,
        "check_in_date": args.check_in,
        "check_out_date": args.check_out,
        "hotel_stars": args.stars,
        "hotel_bed_types": args.bed_type,
        "max_price": args.max_price,
    }
    query = {
        **values,
        "requested_occupancy": {
            "adults": getattr(args, "adults", None),
            "rooms": getattr(args, "rooms", None),
        },
        "supplier_capacity_filter_supported": False,
    }
    return provider_query(args, "fliggy_flyai", "hotel", "search-hotel", values, query)


def variflight_flight_search(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    arguments = {
        "depcity" if args.origin_kind == "city" else "dep": args.origin,
        "arrcity" if args.destination_kind == "city" else "arr": args.destination,
        "date": args.date,
    }
    query = {
        "origin": args.origin,
        "origin_kind": args.origin_kind,
        "destination": args.destination,
        "destination_kind": args.destination_kind,
        "date": args.date,
    }
    return provider_query(
        args, "variflight_aviation", "flight", "searchFlightsByDepArr", arguments, query
    )


def variflight_flight_number(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    values = {"fnum": args.flight_number, "date": args.date, "dep": args.origin, "arr": args.destination}
    return provider_query(
        args, "variflight_aviation", "flight", "searchFlightsByNumber", values, values
    )


def variflight_flight_price(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    arguments = {"dep_city": args.origin, "arr_city": args.destination, "dep_date": args.date}
    return provider_query(
        args, "variflight_aviation", "flight", "getFlightPriceByCities", arguments, arguments
    )


def variflight_flight_comfort(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    values = {"fnum": args.flight_number, "date": args.date, "dep": args.origin, "arr": args.destination}
    return provider_query(
        args, "variflight_aviation", "flight", "flightHappinessIndex", values, values
    )


def variflight_train(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    arguments = {"from": args.origin, "to": args.destination, "date": args.date}
    return provider_query(
        args, "variflight_tripmatch", "train", "searchTrainTicketsByCity", arguments, arguments
    )


def variflight_train_stations(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    arguments = {"query": args.query}
    return provider_query(
        args, "variflight_tripmatch", "train_station", "searchTrainStations", arguments, arguments
    )


def variflight_air_rail(args: argparse.Namespace, *, provider_query) -> dict[str, Any]:
    arguments = {"depcity": args.origin, "arrcity": args.destination, "depdate": args.date}
    return provider_query(
        args,
        "variflight_tripmatch",
        "air_rail_transfer",
        "getFlightAndTrainTransferInfo",
        arguments,
        arguments,
    )
