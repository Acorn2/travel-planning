"""Define the research source command-line options."""
from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path

import execution_log

from .source_common import PREFLIGHT_SOURCES
from .xhs_batch import SORTS
from .xhs_scenes import SCENES
from .xhs_core.xhs_content import RANKS


def iso_date(value: str) -> str:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as error:
        raise argparse.ArgumentTypeError("日期必须是 YYYY-MM-DD") from error
    return value


def iata_code(value: str) -> str:
    code = value.upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        raise argparse.ArgumentTypeError("IATA 代码必须是 3 个英文字母")
    return code


def flight_number(value: str) -> str:
    number = value.upper()
    if not re.fullmatch(r"[A-Z0-9]{2,3}[0-9]{1,4}", number):
        raise argparse.ArgumentTypeError("航班号格式无效，例如 MU2157")
    return number


def add_external_query_options(command: argparse.ArgumentParser, default_limit: int = 10) -> None:
    command.add_argument("--limit", type=int, default=default_limit, choices=range(1, 51), metavar="1-50")
    command.add_argument("--timeout", type=int, default=45, choices=range(5, 181), metavar="5-180")
    command.add_argument(
        "--consent-external-data",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    command.add_argument("--workspace", help="可选：将标准快照直接写入本次研究 workspace")
    command.add_argument("--task-id", help="与 --workspace 同时使用；必须是已分配的 route-data 或 stay-food 任务")


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("必须是大于 0 的整数")
    return number


def add_flyai_flight_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--origin", required=True, help="出发城市或机场")
    command.add_argument("--destination", required=True, help="到达城市或机场")
    command.add_argument("--date", required=True, type=iso_date)
    command.add_argument("--return-date", type=iso_date)
    command.add_argument("--journey-type", type=int, choices=[1, 2], default=1, help="1 直达，2 中转")
    command.add_argument("--seat-class")
    command.add_argument("--max-price", type=float)
    command.add_argument("--sort-type", type=int, choices=range(1, 9), default=2)
    add_external_query_options(command)


def add_flyai_train_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--origin", required=True, help="出发城市或车站")
    command.add_argument("--destination", required=True, help="到达城市或车站")
    command.add_argument("--date", required=True, type=iso_date)
    command.add_argument("--journey-type", type=int, choices=[1, 2], default=1, help="1 直达，2 中转")
    command.add_argument("--seat-class")
    command.add_argument("--train-number")
    command.add_argument("--max-price", type=float)
    command.add_argument("--sort-type", type=int, choices=range(1, 9), default=2)
    add_external_query_options(command)


def build_parser(handlers) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Query travel data sources and verification fallbacks.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    command = subparsers.add_parser("capabilities", help="检查当前可用的数据源")
    command.set_defaults(handler=handlers["capabilities"])

    command = subparsers.add_parser(
        "preflight",
        help="仅探测本次选定来源；全部探测仅用于显式诊断",
    )
    command.add_argument("--source", action="append", choices=PREFLIGHT_SOURCES,
                         help="本次需要检查的可选来源；可重复传入，不探测未选择来源")
    command.add_argument("--all-sources", action="store_true", help="显式诊断全部来源，不用于默认规划")
    command.add_argument(
        "--require",
        action="append",
        choices=PREFLIGHT_SOURCES,
        help="本次行程必须可用的数据源；可重复传入，失败时命令返回非零",
    )
    command.add_argument("--city", default="北京", help="只读 smoke query 使用的城市")
    command.add_argument("--airport", default="PEK", type=iata_code, help="航空 smoke query 使用的机场 IATA 码")
    command.add_argument("--timeout", type=int, default=30, choices=range(5, 181), metavar="5-180")
    command.add_argument(
        "--skip-upstream",
        action="store_true",
        help="只检查本地运行时和 MCP 握手，不访问供应商上游；结果记为 degraded",
    )
    command.set_defaults(handler=handlers["preflight"])

    command = subparsers.add_parser("weather", help="查询近期天气、降雨、紫外线和日出日落")
    command.add_argument("--location", help="城市或地点名")
    command.add_argument("--latitude", type=float)
    command.add_argument("--longitude", type=float)
    command.add_argument("--name", help="坐标对应的显示名称")
    command.add_argument("--days", type=int, default=7, choices=range(1, 17), metavar="1-16")
    command.set_defaults(handler=handlers["weather"])

    command = subparsers.add_parser("xhs-health", help="检查本机小红书 HTTP MCP 协议和工具契约")
    command.set_defaults(handler=handlers["xhs_health"])

    command = subparsers.add_parser("xhs-login-status", help="检查小红书本机登录态")
    command.add_argument("--resume-account", action="store_true", help="仅在本人处理限制后实时复查并恢复账号")
    command.set_defaults(handler=handlers["xhs_login_status"])

    command = subparsers.add_parser("xhs-state", help="汇总当前工作区最新搜索和评论观察；不探测上游")
    command.add_argument("--workspace", required=True)
    command.set_defaults(handler=handlers["xhs_state"])

    command = subparsers.add_parser("xhs-sample", help="自动去重读取发现候选，直到小红书详情采样配额达标")
    command.add_argument("--workspace", required=True)
    command.add_argument("--destination", help="限定已确认路线中的单个城市；省略时按路线顺序补足未达标城市")
    command.add_argument("--batch-size", type=int, default=4, choices=range(1, 9))
    command.add_argument("--note-ids", action="append", default=[])
    command.set_defaults(handler=handlers["xhs_sample"])

    command = subparsers.add_parser("xhs-review", help="本地分批读取正文、图片提示与完整讨论串，不请求上游")
    command.add_argument("--workspace", required=True)
    command.add_argument("--note-id", help="省略时读取第一篇未完成审查的正式研究笔记")
    command.add_argument("--offset", type=int, default=0, choices=range(0, 10000))
    command.add_argument("--limit", type=int, default=5, choices=range(1, 11))
    command.add_argument("--body-offset", type=int, default=0, help="正文字符偏移，沿用 body_reading.next_offset")
    command.add_argument("--cursor", help="评论片段游标，原样沿用 next_cursor；包含观察身份")
    command.add_argument("--body-limit", type=int, default=4000, choices=range(1, 12001), metavar="1..12000", help="每页正文字符数，默认4000")
    command.add_argument("--all-pending", action="store_true")
    command.set_defaults(handler=handlers["xhs_review"])

    command = subparsers.add_parser("xhs-save-review", help="按笔记合并语义审查结论")
    command.add_argument("--workspace", required=True)
    command.add_argument("--input", type=Path, required=True)
    command.set_defaults(handler=handlers["xhs_save_review"])

    command = subparsers.add_parser("xhs-batch", help="按旅行场景批量搜索，逐组保存断点")
    command.add_argument("--workspace", required=True)
    command.add_argument("--destination", required=True)
    command.add_argument("--scene", action="append", choices=SCENES)
    command.add_argument("--query-file", type=Path)
    command.add_argument("--note-type", choices=["all", "video", "image"], default="image")
    command.add_argument("--publish-time", choices=["all", "day", "week", "half_year"], default="half_year")
    command.add_argument("--filter-mode", choices=["lenient", "strict"], default="lenient")
    mode = command.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--resume", action="store_true")
    mode.add_argument("--refresh", action="store_true")
    command.add_argument("--timeout", type=positive_int, default=110)
    command.set_defaults(handler=handlers["xhs_batch"])

    command = subparsers.add_parser("xhs-rank", help="离线重排本城历史候选并查看所有命中来源")
    command.add_argument("--workspace", required=True)
    command.add_argument("--destination", required=True)
    command.add_argument("--topic", choices=["eat", "play"])
    command.add_argument("--rank", choices=RANKS, default="relevance")
    command.add_argument("--min-comments", type=positive_int, default=0)
    command.add_argument("--min-likes", type=positive_int, default=0)
    command.add_argument("--threshold-mode", choices=["any", "all"], default="all")
    command.add_argument("--include-any", nargs="+", default=[])
    command.add_argument("--exclude-any", nargs="+", default=[])
    command.add_argument("--limit", type=positive_int, default=20)
    command.set_defaults(handler=handlers["xhs_rank"])

    for name in ("xhs-search", "xhs-discover"):
        command = subparsers.add_parser(name, help="小红书开放发现与可追溯补查")
        command.add_argument("--destination", required=name == "xhs-discover", help="单个目的地名称，不带天数")
        command.add_argument("--topic", choices=["eat", "play"], required=name == "xhs-discover")
        if name == "xhs-search":
            command.add_argument("--keyword", required=True)
            command.add_argument("--search-stage", choices=["discovery", "scene", "detail"], default="discovery")
            command.add_argument("--target-source-id", help="具体对象来自已读来源的 ID")
            command.add_argument("--user-request", help="仅用户明确指定查询时填写其真实要求")
        else:
            command.add_argument("--workspace", required=True)
            command.set_defaults(search_stage="discovery")
        command.add_argument("--filter-mode", choices=["lenient", "strict"], default="lenient")
        command.add_argument("--sort-by", choices=SORTS, default="relevance")
        command.add_argument("--note-type", choices=["all", "video", "image"], default="image" if name == "xhs-discover" else "all")
        command.add_argument("--publish-time", choices=["all", "day", "week", "half_year"], default="half_year" if name == "xhs-discover" else "all")
        command.add_argument("--search-scope", choices=["all"], default="all")
        command.add_argument("--location", choices=["all"], default="all")
        command.add_argument("--limit", type=int, default=20, choices=range(1, 21), metavar="1-20")
        command.set_defaults(handler=handlers["xhs_search"])

    command = subparsers.add_parser("xhs-detail", help="读取已搜索到的小红书笔记详情")
    command.add_argument("--note-id", required=True)
    command.add_argument(
        "--all-comments",
        action="store_true", default=True,
        help="默认滚动读取有限评论样本（不是全集）",
    )
    command.add_argument(
        "--comment-limit",
        type=int,
        default=25,
        choices=range(1, 101),
        metavar="1-100",
        help="扩展评论模式下的一级评论上限",
    )
    command.add_argument(
        "--include-replies",
        action="store_true", default=True,
        help="默认在扩展模式下展开二级回复",
    )
    command.add_argument(
        "--reply-limit",
        type=int,
        default=30,
        choices=range(1, 1001),
        metavar="1-1000",
        help="扩展评论模式下跳过回复数超过该阈值的评论",
    )
    command.add_argument(
        "--scroll-speed",
        choices=["normal", "fast"],
        default="normal",
        help="扩展评论模式下的滚动速度，默认 normal",
    )
    command.add_argument("--capture-purpose", choices=["research", "diagnostic"], default="research")
    command.add_argument("--diagnostic-reason", help="诊断抓取的具体原因；不计入正式研究")
    command.set_defaults(handler=handlers["xhs_detail"])

    command = subparsers.add_parser("xhs-images", help="临时准备已读笔记的1至3张图片，供看图提取信息")
    command.add_argument("--expected-digest", help="原样使用 image_reading.image_manifest_digest，防止混用刷新后的图片")
    command.add_argument("--note-id", required=True)
    command.add_argument("--indices", type=int, nargs="+", required=True, help="图片序号，从1开始；最多3张")
    command.set_defaults(handler=handlers["xhs_images"])

    command = subparsers.add_parser("amap-place", help="查询高德 POI 或景区入口")
    command.add_argument("--keywords", required=True)
    command.add_argument("--city", required=True)
    command.add_argument("--limit", type=int, default=5, choices=range(1, 26), metavar="1-25")
    command.set_defaults(handler=handlers["amap_place"])

    command = subparsers.add_parser("osm-place", help="通过 OpenStreetMap 查询境外地点或入口候选")
    command.add_argument("--query", required=True, help="尽量包含当地语言名称、城市和国家")
    command.add_argument("--countrycodes", help="可选 ISO 3166-1 alpha-2 国家码，如 jp、fr")
    command.add_argument("--language", default="zh-CN,en")
    command.add_argument("--limit", type=int, default=3, choices=range(1, 6), metavar="1-5")
    command.set_defaults(handler=handlers["osm_place"])

    command = subparsers.add_parser("amap-route", help="查询高德步行、公交/地铁或驾车路线")
    command.add_argument("--origin", required=True, help="起点经纬度，lon,lat")
    command.add_argument("--destination", required=True, help="终点经纬度，lon,lat")
    command.add_argument("--mode", choices=["walking", "transit", "driving"], required=True)
    command.add_argument("--city", help="城市名或 citycode；公交/地铁必填")
    command.add_argument("--limit", type=int, default=3, choices=range(1, 6), metavar="1-5")
    command.set_defaults(handler=handlers["amap_route"])

    command = subparsers.add_parser("flyai-flight", help="通过飞猪 FlyAI 查询航班候选")
    add_flyai_flight_options(command)
    command.set_defaults(handler=handlers["flyai_flight"])

    command = subparsers.add_parser(
        "flyai-flight-coverage",
        help="按最早、最晚、时长、价格和推荐排序查询航班可行性边界",
    )
    add_flyai_flight_options(command)
    command.add_argument("--dimension", action="append", choices=["time", "price", "recommendation"],
                         help="只查询需要比较的维度；可重复指定，省略时兼容旧全排序")
    command.set_defaults(handler=handlers["flyai_flight_coverage"])

    command = subparsers.add_parser("flyai-train", help="通过飞猪 FlyAI 查询火车候选")
    add_flyai_train_options(command)
    command.set_defaults(handler=handlers["flyai_train"])

    command = subparsers.add_parser(
        "flyai-train-coverage",
        help="按最早、最晚、时长、价格和推荐排序查询火车可行性边界",
    )
    add_flyai_train_options(command)
    command.add_argument("--dimension", action="append", choices=["time", "price", "recommendation"],
                         help="只查询需要比较的维度；可重复指定，省略时兼容旧全排序")
    command.set_defaults(handler=handlers["flyai_train_coverage"])

    command = subparsers.add_parser("flyai-hotel", help="通过飞猪 FlyAI 查询酒店候选")
    command.add_argument("--destination", required=True, help="国家、省、市或区")
    command.add_argument("--check-in", required=True, type=iso_date)
    command.add_argument("--check-out", required=True, type=iso_date)
    command.add_argument("--keywords")
    command.add_argument("--poi", help="附近景点或地标")
    command.add_argument("--hotel-type", choices=["酒店", "民宿", "客栈"])
    command.add_argument("--stars", help="逗号分隔星级，例如 4,5")
    command.add_argument("--bed-type", choices=["大床房", "双床房", "多床房"])
    command.add_argument("--adults", type=positive_int, help="本次入住成人数；用于记录需求，不代表供应商已按人数校验库存")
    command.add_argument("--rooms", type=positive_int, help="本次所需房间数；用于记录需求，不代表供应商已确认多间同房型库存")
    command.add_argument("--max-price", type=float)
    command.add_argument("--sort", choices=["distance_asc", "rate_desc", "price_asc", "price_desc", "no_rank"], default="no_rank")
    add_external_query_options(command)
    command.set_defaults(handler=handlers["flyai_hotel"])

    command = subparsers.add_parser("variflight-flight", help="通过飞常准 Aviation MCP 查询航班运行候选")
    command.add_argument("--origin", required=True, type=iata_code)
    command.add_argument("--origin-kind", choices=["city", "airport"], default="city")
    command.add_argument("--destination", required=True, type=iata_code)
    command.add_argument("--destination-kind", choices=["city", "airport"], default="city")
    command.add_argument("--date", required=True, type=iso_date)
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_flight_search"])

    command = subparsers.add_parser("variflight-flight-number", help="通过飞常准查询指定航班")
    command.add_argument("--flight-number", required=True, type=flight_number)
    command.add_argument("--date", required=True, type=iso_date)
    command.add_argument("--origin", type=iata_code, help="可选出发机场 IATA 代码")
    command.add_argument("--destination", type=iata_code, help="可选到达机场 IATA 代码")
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_flight_number"])

    command = subparsers.add_parser("variflight-flight-price", help="通过飞常准查询城市间舱位价格")
    command.add_argument("--origin", required=True, type=iata_code, help="出发城市 IATA 代码")
    command.add_argument("--destination", required=True, type=iata_code, help="到达城市 IATA 代码")
    command.add_argument("--date", required=True, type=iso_date)
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_flight_price"])

    command = subparsers.add_parser("variflight-flight-comfort", help="通过飞常准查询指定航班舒适度与准点等信息")
    command.add_argument("--flight-number", required=True, type=flight_number)
    command.add_argument("--date", required=True, type=iso_date)
    command.add_argument("--origin", type=iata_code, help="可选出发机场 IATA 代码")
    command.add_argument("--destination", type=iata_code, help="可选到达机场 IATA 代码")
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_flight_comfort"])

    command = subparsers.add_parser("variflight-train", help="通过飞常准 Tripmatch MCP 查询火车票候选")
    command.add_argument("--origin", required=True, help="出发城市")
    command.add_argument("--destination", required=True, help="到达城市")
    command.add_argument("--date", required=True, type=iso_date)
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_train"])

    command = subparsers.add_parser("variflight-train-stations", help="通过飞常准 Tripmatch MCP 检索车站")
    command.add_argument("--query", required=True)
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_train_stations"])

    command = subparsers.add_parser("variflight-air-rail", help="通过飞常准 Tripmatch MCP 查询空铁联运候选")
    command.add_argument("--origin", required=True, type=iata_code, help="出发城市 IATA 代码")
    command.add_argument("--destination", required=True, type=iata_code, help="到达城市 IATA 代码")
    command.add_argument("--date", required=True, type=iso_date)
    add_external_query_options(command)
    command.set_defaults(handler=handlers["variflight_air_rail"])

    command = subparsers.add_parser("fallback", help="生成用户可手动查询的 action_links")
    command.add_argument("--kind", choices=["attraction", "train", "ctrip", "map", "weather", "xiaohongshu"], required=True)
    command.add_argument("--date")
    command.add_argument("--origin")
    command.add_argument("--destination")
    command.add_argument("--city")
    command.add_argument("--keywords")
    command.add_argument("--travelers")
    command.add_argument("--fields")
    command.add_argument("--product", help="携程产品类型，例如酒店/航班/大巴/门票/餐厅")
    command.add_argument("--map-provider", choices=["amap", "google"], default="amap", help="地图手动入口；中国境内默认高德，境外可选 Google")
    command.add_argument("--url", help="已核验的景区官方 HTTPS 地址")
    command.add_argument("--recheck", default="建议出发前再次复核")
    command.set_defaults(handler=handlers["fallback"])
    for name, query_parser in subparsers.choices.items():
        if name in {"capabilities", "fallback"}:
            continue
        if name in {"xhs-search", "xhs-detail", "xhs-discover", "xhs-sample"}:
            query_parser.add_argument("--timeout", type=positive_int, default=110)
        existing = {action.dest for action in query_parser._actions}
        if "workspace" not in existing:
            query_parser.add_argument("--workspace", help="本次研究工作区；用于短时复用和执行计时")
        if "task_id" not in existing:
            query_parser.add_argument("--task-id", help="记录调用所属任务；非报价查询可省略")
        query_parser.add_argument("--phase", type=execution_log.identifier,
                                  help="调用所属研究阶段；省略时按命令类型分类")
        if name not in {"xhs-batch", "xhs-rank", "xhs-health", "xhs-images", "xhs-save-review", "xhs-state", "xhs-sample", "xhs-review"}:
            query_parser.add_argument("--refresh", action="store_true", help="忽略本次工作区的有效复用记录，重新请求")
    return parser
