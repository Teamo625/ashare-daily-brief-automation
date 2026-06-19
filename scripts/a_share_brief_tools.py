#!/usr/bin/env python3
import argparse
import json
import os
import ssl
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib import error, request

import pandas as pd
import tushare as ts


WORKDIR = Path(__file__).resolve().parents[1]
OUTPUT_DIR = WORKDIR / "outputs"
SECRET_FILE = WORKDIR / ".secrets" / "feishu.env"


INDEX_CODES = {
    "上证综指": "000001.SH",
    "深证成指": "399001.SZ",
    "创业板指": "399006.SZ",
    "科创50": "000688.SH",
    "沪深300": "000300.SH",
    "中证500": "000905.SH",
    "中证1000": "000852.SH",
    "北证50": "899050.BJ",
}

AI_BASKETS = {
    "半导体": [
        "688981.SH",
        "688256.SH",
        "688012.SH",
        "688041.SH",
        "688008.SH",
        "688126.SH",
        "688047.SH",
        "002371.SZ",
        "603986.SH",
        "300604.SZ",
        "002049.SZ",
    ],
    "光通信": [
        "300308.SZ",
        "300502.SZ",
        "002281.SZ",
        "300394.SZ",
        "688205.SH",
        "300620.SZ",
        "300570.SZ",
        "002463.SZ",
    ],
    "AI服务器/PCB/液冷": [
        "000977.SZ",
        "601138.SH",
        "002463.SZ",
        "603019.SH",
        "002916.SZ",
        "300476.SZ",
        "301308.SZ",
        "300502.SZ",
        "300394.SZ",
        "002837.SZ",
    ],
    "AI应用/机器人": [
        "688111.SH",
        "688327.SH",
        "300033.SZ",
        "002230.SZ",
        "300024.SZ",
        "300124.SZ",
        "300496.SZ",
        "002747.SZ",
        "002472.SZ",
        "688017.SH",
    ],
}

TUSHARE_FALLBACK_SOURCES = {
    "行业/概念/板块资金": [
        "交易所行情与公告、指数公司公告",
        "东方财富/同花顺/申万行业页面或 ETF/代表股篮子",
        "权威财经媒体对板块成交、涨跌幅、资金流的复盘",
    ],
    "公告/业绩预告/风险提示": [
        "上交所、深交所、北交所公告检索",
        "巨潮资讯网公司公告",
        "上市公司投资者关系页面",
    ],
    "涨跌停/连板/情绪": [
        "交易所行情、东方财富涨跌停池",
        "同花顺涨停复盘、权威财经媒体情绪复盘",
    ],
    "宏观/信用/利率/汇率": [
        "国家统计局、中国人民银行、国家外汇管理局、财政部、海关总署",
        "中国外汇交易中心、中债估值、Fed/BLS/BEA/ISM",
        "权威财经媒体对已公布官方数据的解读",
    ],
    "AI产业链": [
        "SIA/WSTS/SEMI/Omdia 等行业协会或研究机构",
        "英伟达、AMD、Broadcom、Marvell、Micron、ASML 等公司财报和公告",
        "工信部、交易所互动易、公司公告和风险提示",
    ],
}


def compact_float(value: Any, digits: int = 2) -> Any:
    if pd.isna(value):
        return None
    try:
        return round(float(value), digits)
    except Exception:
        return value


def parse_env_file(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.exists():
        return result
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in {"FEISHU_WEBHOOK_URL", "FEISHU_WEBHOOK_KEYWORD"}:
            continue
        result[key] = value.strip().strip("'\"")
    return result


def get_feishu_config() -> tuple[str | None, str | None]:
    url = os.environ.get("FEISHU_WEBHOOK_URL") or os.environ.get("LARK_WEBHOOK_URL")
    keyword = os.environ.get("FEISHU_WEBHOOK_KEYWORD")
    if not url:
        fallback = parse_env_file(SECRET_FILE)
        url = fallback.get("FEISHU_WEBHOOK_URL")
        keyword = keyword or fallback.get("FEISHU_WEBHOOK_KEYWORD")
    return url, keyword


def safe_call(name: str, fn: Callable[[], pd.DataFrame], errors: dict[str, str]) -> pd.DataFrame:
    try:
        df = fn()
        if df is None:
            return pd.DataFrame()
        return df
    except Exception as exc:
        errors[name] = f"{type(exc).__name__}: {str(exc)[:300]}"
        return pd.DataFrame()


def build_permission_fallbacks(errors: dict[str, str]) -> list[dict[str, Any]]:
    permission_hits = []
    markers = ("无权限", "权限", "permission", "积分", "频率超限", "frequency")
    for api_name, message in errors.items():
        if any(marker.lower() in message.lower() for marker in markers):
            permission_hits.append({"api": api_name, "error": message})
    if not permission_hits:
        return []
    return [
        {
            "reason": "Tushare interface permission/frequency limit",
            "failed_interfaces": permission_hits,
            "required_action": "联网检索替代数据，并在简报中标注替代来源、可信度和口径差异。",
            "fallback_sources": TUSHARE_FALLBACK_SOURCES,
        }
    ]


def require_columns(df: pd.DataFrame, cols: list[str], name: str) -> None:
    missing = [col for col in cols if col not in df.columns]
    if missing:
        raise RuntimeError(f"{name} missing columns: {','.join(missing)}")


def recent_trade_dates(cal: pd.DataFrame, end_date: str, count: int) -> list[str]:
    dates = (
        cal[(cal["is_open"] == 1) & (cal["cal_date"] <= end_date)]["cal_date"]
        .sort_values()
        .tail(count)
        .tolist()
    )
    return dates


def summarize_index(df: pd.DataFrame, base_date: str, ytd_start: str) -> dict[str, Any]:
    if df.empty:
        return {}
    data = df.sort_values("trade_date").copy()
    latest = data[data["trade_date"] == base_date]
    if latest.empty:
        latest = data.tail(1)
    latest_row = latest.iloc[-1]
    out = {
        "close": compact_float(latest_row.get("close"), 2),
        "day_pct": compact_float(latest_row.get("pct_chg"), 2),
        "amount_billion": compact_float(latest_row.get("amount", 0) / 100000, 2),
    }
    close = float(latest_row.get("close"))
    for label, sessions in [("5d", 5), ("20d", 20), ("60d", 60)]:
        hist = data[data["trade_date"] <= base_date].tail(sessions + 1)
        if len(hist) >= 2:
            out[f"{label}_pct"] = compact_float((close / float(hist.iloc[0]["close"]) - 1) * 100, 2)
    ytd = data[(data["trade_date"] >= ytd_start) & (data["trade_date"] <= base_date)]
    if len(ytd) >= 2:
        out["ytd_pct"] = compact_float((close / float(ytd.iloc[0]["close"]) - 1) * 100, 2)
    if len(data[data["trade_date"] <= base_date]) >= 20:
        last20 = data[data["trade_date"] <= base_date].tail(20)
        out["vs_20d_high_pct"] = compact_float((close / float(last20["close"].max()) - 1) * 100, 2)
        out["vs_20d_low_pct"] = compact_float((close / float(last20["close"].min()) - 1) * 100, 2)
    return out


def top_records(df: pd.DataFrame, sort_col: str, columns: list[str], n: int = 10, asc: bool = False) -> list[dict[str, Any]]:
    if df.empty or sort_col not in df.columns:
        return []
    work = df.dropna(subset=[sort_col]).sort_values(sort_col, ascending=asc).head(n)
    return [
        {col: compact_float(row[col]) if isinstance(row.get(col), (int, float)) else row.get(col) for col in columns if col in row.index}
        for _, row in work.iterrows()
    ]


def weighted_pct(df: pd.DataFrame, codes: list[str], weight_col: str = "total_mv") -> float | None:
    sub = df[df["ts_code"].isin(codes)].dropna(subset=["pct_chg"])
    if sub.empty:
        return None
    if weight_col in sub.columns and sub[weight_col].notna().sum() > 0:
        weights = sub[weight_col].fillna(0).clip(lower=0)
        if weights.sum() > 0:
            return float((sub["pct_chg"] * weights).sum() / weights.sum())
    return float(sub["pct_chg"].mean())


def collect_snapshot() -> Path:
    token = os.environ.get("TUSHARE_TOKEN")
    if not token:
        raise RuntimeError("TUSHARE_TOKEN missing")

    pro = ts.pro_api(token)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    errors: dict[str, str] = {}

    today = datetime.now().strftime("%Y%m%d")
    cal = safe_call(
        "trade_cal",
        lambda: pro.trade_cal(exchange="SSE", start_date="20250101", end_date="20260630"),
        errors,
    )
    require_columns(cal, ["cal_date", "is_open", "pretrade_date"], "trade_cal")
    cal["is_open"] = pd.to_numeric(cal["is_open"], errors="coerce").fillna(0).astype(int)
    cal = cal.drop_duplicates("cal_date").sort_values("cal_date")

    row_today = cal[cal["cal_date"] == today]
    if not row_today.empty and int(row_today.iloc[0]["is_open"]) == 1:
        base_date = today
    elif not row_today.empty and pd.notna(row_today.iloc[0].get("pretrade_date")):
        base_date = str(row_today.iloc[0]["pretrade_date"])
    else:
        base_date = cal[(cal["cal_date"] < today) & (cal["is_open"] == 1)]["cal_date"].max()
    next_open_rows = cal[(cal["cal_date"] > today) & (cal["is_open"] == 1)]
    next_trade_date = str(next_open_rows.iloc[0]["cal_date"]) if not next_open_rows.empty else None
    is_today_open = bool((not row_today.empty) and int(row_today.iloc[0]["is_open"]) == 1)
    ytd_start = str(cal[(cal["cal_date"] >= today[:4] + "0101") & (cal["is_open"] == 1)].iloc[0]["cal_date"])
    hist_start = str(cal[(cal["is_open"] == 1) & (cal["cal_date"] <= base_date)].tail(90).iloc[0]["cal_date"])

    trade_dates_20 = recent_trade_dates(cal, base_date, 20)
    trade_dates_5 = trade_dates_20[-5:]

    index_summary: dict[str, dict[str, Any]] = {}
    for label, code in INDEX_CODES.items():
        df = safe_call(
            f"index_daily_{code}",
            lambda code=code: pro.index_daily(ts_code=code, start_date=ytd_start, end_date=base_date),
            errors,
        )
        if not df.empty:
            require_columns(df, ["trade_date", "close", "pct_chg", "amount"], f"index_daily_{code}")
            index_summary[label] = summarize_index(df, base_date, ytd_start)
        time.sleep(0.08)

    daily = safe_call(
        "daily",
        lambda: pro.daily(
            trade_date=base_date,
            fields="ts_code,trade_date,open,high,low,close,pre_close,change,pct_chg,vol,amount",
        ),
        errors,
    )
    require_columns(daily, ["ts_code", "pct_chg", "amount", "close"], "daily")
    daily = daily.drop_duplicates("ts_code")
    daily["pct_chg"] = pd.to_numeric(daily["pct_chg"], errors="coerce")
    daily["amount"] = pd.to_numeric(daily["amount"], errors="coerce")

    basic = safe_call(
        "daily_basic",
        lambda: pro.daily_basic(
            trade_date=base_date,
            fields="ts_code,trade_date,total_mv,circ_mv,turnover_rate,volume_ratio,pe,pb,ps,dv_ratio",
        ),
        errors,
    )
    if not basic.empty:
        basic = basic.drop_duplicates("ts_code")
        for col in ["total_mv", "circ_mv", "turnover_rate", "volume_ratio", "pe", "pb", "ps", "dv_ratio"]:
            if col in basic.columns:
                basic[col] = pd.to_numeric(basic[col], errors="coerce")

    stock_basic = safe_call(
        "stock_basic",
        lambda: pro.stock_basic(
            exchange="",
            list_status="L",
            fields="ts_code,symbol,name,area,industry,market,list_date",
        ),
        errors,
    )
    if not stock_basic.empty:
        stock_basic = stock_basic.drop_duplicates("ts_code")

    market = daily.merge(basic, on=["ts_code", "trade_date"], how="left").merge(stock_basic, on="ts_code", how="left")

    for col in ["pct_chg", "amount", "total_mv", "turnover_rate", "pe", "pb"]:
        if col in market.columns:
            market[col] = pd.to_numeric(market[col], errors="coerce")

    total_amount_billion = float(market["amount"].sum() / 100000) if "amount" in market else None
    breadth = {
        "stocks": int(market["ts_code"].nunique()),
        "up": int((market["pct_chg"] > 0).sum()),
        "down": int((market["pct_chg"] < 0).sum()),
        "flat": int((market["pct_chg"] == 0).sum()),
        "limit_up_rough": int((market["pct_chg"] >= 9.8).sum()),
        "limit_down_rough": int((market["pct_chg"] <= -9.8).sum()),
        "median_pct": compact_float(market["pct_chg"].median(), 2),
        "mean_pct": compact_float(market["pct_chg"].mean(), 2),
        "amount_billion": compact_float(total_amount_billion, 2),
    }

    hist_market: dict[str, Any] = {}
    hist_frames = []
    for date in trade_dates_20:
        part = safe_call(
            f"daily_{date}",
            lambda date=date: pro.daily(trade_date=date, fields="ts_code,trade_date,pct_chg,amount"),
            errors,
        )
        if not part.empty:
            hist_frames.append(part)
        time.sleep(0.05)
    if hist_frames:
        hist_daily = pd.concat(hist_frames, ignore_index=True)
        hist_daily["pct_chg"] = pd.to_numeric(hist_daily["pct_chg"], errors="coerce")
        hist_daily["amount"] = pd.to_numeric(hist_daily["amount"], errors="coerce")
        by_date = hist_daily.groupby("trade_date").agg(
            amount=("amount", lambda s: float(s.sum() / 100000)),
            up=("pct_chg", lambda s: int((s > 0).sum())),
            down=("pct_chg", lambda s: int((s < 0).sum())),
            median_pct=("pct_chg", "median"),
        )
        hist_market = {
            "avg_amount_5d_billion": compact_float(by_date.tail(5)["amount"].mean(), 2),
            "avg_amount_20d_billion": compact_float(by_date.tail(20)["amount"].mean(), 2),
            "latest_amount_vs_5d_pct": compact_float((total_amount_billion / by_date.tail(5)["amount"].mean() - 1) * 100, 2)
            if total_amount_billion and by_date.tail(5)["amount"].mean()
            else None,
            "latest_amount_vs_20d_pct": compact_float((total_amount_billion / by_date.tail(20)["amount"].mean() - 1) * 100, 2)
            if total_amount_billion and by_date.tail(20)["amount"].mean()
            else None,
            "latest_median_pct": compact_float(by_date.iloc[-1]["median_pct"], 2),
            "five_day_median_pct_avg": compact_float(by_date.tail(5)["median_pct"].mean(), 2),
            "daily_breadth_tail": [
                {
                    "trade_date": idx,
                    "amount_billion": compact_float(row["amount"], 2),
                    "up": int(row["up"]),
                    "down": int(row["down"]),
                    "median_pct": compact_float(row["median_pct"], 2),
                }
                for idx, row in by_date.tail(5).iterrows()
            ],
        }

    moneyflow = safe_call(
        "moneyflow",
        lambda: pro.moneyflow(
            trade_date=base_date,
            fields="ts_code,trade_date,buy_sm_amount,sell_sm_amount,buy_md_amount,sell_md_amount,buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount,net_mf_amount",
        ),
        errors,
    )
    money_summary: dict[str, Any] = {}
    if not moneyflow.empty:
        moneyflow = moneyflow.drop_duplicates("ts_code")
        for col in moneyflow.columns:
            if col not in {"ts_code", "trade_date"}:
                moneyflow[col] = pd.to_numeric(moneyflow[col], errors="coerce")
        mf = moneyflow.merge(stock_basic[["ts_code", "name", "industry"]] if not stock_basic.empty else pd.DataFrame(), on="ts_code", how="left")
        money_summary = {
            "net_mf_billion": compact_float(mf["net_mf_amount"].sum() / 10000, 2) if "net_mf_amount" in mf else None,
            "large_elg_net_billion": compact_float(((mf.get("buy_lg_amount", 0) - mf.get("sell_lg_amount", 0)) + (mf.get("buy_elg_amount", 0) - mf.get("sell_elg_amount", 0))).sum() / 10000, 2),
            "top_net_in": top_records(mf, "net_mf_amount", ["ts_code", "name", "industry", "net_mf_amount"], 8, asc=False),
            "top_net_out": top_records(mf, "net_mf_amount", ["ts_code", "name", "industry", "net_mf_amount"], 8, asc=True),
        }

    hsgt = safe_call("moneyflow_hsgt", lambda: pro.moneyflow_hsgt(start_date=trade_dates_20[0], end_date=base_date), errors)
    hsgt_summary: dict[str, Any] = {}
    if not hsgt.empty:
        for col in hsgt.columns:
            if col != "trade_date":
                hsgt[col] = pd.to_numeric(hsgt[col], errors="coerce")
        hsgt = hsgt.drop_duplicates("trade_date").sort_values("trade_date")
        last_hsgt = hsgt.iloc[-1].to_dict()
        north_col = "north_money" if "north_money" in hsgt.columns else None
        hsgt_summary = {
            "latest": {k: compact_float(v, 2) for k, v in last_hsgt.items()},
            "north_5d_billion": compact_float(hsgt.tail(5)[north_col].sum(), 2) if north_col else None,
            "north_20d_billion": compact_float(hsgt.tail(20)[north_col].sum(), 2) if north_col else None,
        }

    top_list = safe_call(
        "top_list",
        lambda: pro.top_list(trade_date=base_date),
        errors,
    )
    top_inst = safe_call(
        "top_inst",
        lambda: pro.top_inst(trade_date=base_date),
        errors,
    )

    industry_summary: list[dict[str, Any]] = []
    if "industry" in market.columns:
        ind = (
            market.dropna(subset=["industry"])
            .groupby("industry")
            .agg(
                stocks=("ts_code", "nunique"),
                mean_pct=("pct_chg", "mean"),
                median_pct=("pct_chg", "median"),
                amount_billion=("amount", lambda s: float(s.sum() / 100000)),
                up_ratio=("pct_chg", lambda s: float((s > 0).mean() * 100)),
                limit_up=("pct_chg", lambda s: int((s >= 9.8).sum())),
            )
            .reset_index()
        )
        ind = ind[ind["stocks"] >= 8].sort_values(["mean_pct", "amount_billion"], ascending=[False, False])
        industry_summary = [
            {
                "industry": row["industry"],
                "stocks": int(row["stocks"]),
                "mean_pct": compact_float(row["mean_pct"], 2),
                "median_pct": compact_float(row["median_pct"], 2),
                "amount_billion": compact_float(row["amount_billion"], 2),
                "up_ratio": compact_float(row["up_ratio"], 1),
                "limit_up": int(row["limit_up"]),
            }
            for _, row in ind.head(15).iterrows()
        ]
        weak = ind.sort_values(["mean_pct", "amount_billion"], ascending=[True, False]).head(10)
        weak_industry_summary = [
            {
                "industry": row["industry"],
                "stocks": int(row["stocks"]),
                "mean_pct": compact_float(row["mean_pct"], 2),
                "median_pct": compact_float(row["median_pct"], 2),
                "amount_billion": compact_float(row["amount_billion"], 2),
                "up_ratio": compact_float(row["up_ratio"], 1),
                "limit_up": int(row["limit_up"]),
            }
            for _, row in weak.iterrows()
        ]
    else:
        weak_industry_summary = []

    ai_summary: dict[str, Any] = {}
    name_map = stock_basic.set_index("ts_code")["name"].to_dict() if not stock_basic.empty else {}
    for theme, codes in AI_BASKETS.items():
        sub = market[market["ts_code"].isin(codes)].copy()
        if sub.empty:
            continue
        sub["basket_weight_pct"] = sub["total_mv"] / sub["total_mv"].sum() * 100 if "total_mv" in sub else None
        ai_summary[theme] = {
            "stocks_covered": int(sub["ts_code"].nunique()),
            "equal_weight_pct": compact_float(sub["pct_chg"].mean(), 2),
            "mv_weight_pct": compact_float(weighted_pct(sub, codes), 2),
            "amount_billion": compact_float(sub["amount"].sum() / 100000, 2),
            "up_ratio": compact_float((sub["pct_chg"] > 0).mean() * 100, 1),
            "leaders": [
                {
                    "ts_code": row["ts_code"],
                    "name": row.get("name") or name_map.get(row["ts_code"]),
                    "pct_chg": compact_float(row["pct_chg"], 2),
                    "amount_billion": compact_float(row.get("amount", 0) / 100000, 2),
                    "pe": compact_float(row.get("pe"), 1),
                    "pb": compact_float(row.get("pb"), 1),
                }
                for _, row in sub.sort_values("pct_chg", ascending=False).head(5).iterrows()
            ],
            "laggards": [
                {
                    "ts_code": row["ts_code"],
                    "name": row.get("name") or name_map.get(row["ts_code"]),
                    "pct_chg": compact_float(row["pct_chg"], 2),
                    "amount_billion": compact_float(row.get("amount", 0) / 100000, 2),
                    "pe": compact_float(row.get("pe"), 1),
                    "pb": compact_float(row.get("pb"), 1),
                }
                for _, row in sub.sort_values("pct_chg", ascending=True).head(4).iterrows()
            ],
        }

    valuation = {}
    for bucket, filt in {
        "all_a": market["pe"].notna() if "pe" in market else pd.Series(dtype=bool),
        "ai_baskets": market["ts_code"].isin(sorted({code for codes in AI_BASKETS.values() for code in codes})) if not market.empty else pd.Series(dtype=bool),
    }.items():
        sub = market[filt].copy() if len(filt) else pd.DataFrame()
        if not sub.empty:
            valuation[bucket] = {
                "pe_median": compact_float(sub["pe"].median(), 1) if "pe" in sub else None,
                "pb_median": compact_float(sub["pb"].median(), 1) if "pb" in sub else None,
                "pe_p75": compact_float(sub["pe"].quantile(0.75), 1) if "pe" in sub else None,
                "positive_pe_count": int(sub["pe"].notna().sum()) if "pe" in sub else 0,
            }

    forecast = safe_call(
        "forecast_recent",
        lambda: pro.forecast(
            ann_date="20260618",
            fields="ts_code,ann_date,end_date,type,p_change_min,p_change_max,net_profit_min,net_profit_max,last_parent_net,first_ann_date,summary,change_reason",
        ),
        errors,
    )

    snapshot = {
        "generated_at": now,
        "today": today,
        "is_today_open": is_today_open,
        "base_date": base_date,
        "next_trade_date": next_trade_date,
        "trade_dates_5": trade_dates_5,
        "trade_dates_20_first": trade_dates_20[0] if trade_dates_20 else None,
        "hist_start": hist_start,
        "ytd_start": ytd_start,
        "index_summary": index_summary,
        "breadth": breadth,
        "hist_market": hist_market,
        "industry_top": industry_summary,
        "industry_weak": weak_industry_summary,
        "moneyflow": money_summary,
        "hsgt": hsgt_summary,
        "ai_summary": ai_summary,
        "valuation": valuation,
        "top_stocks": {
            "gainers": top_records(market.merge(stock_basic[["ts_code", "name", "industry"]], on="ts_code", how="left", suffixes=("", "_sb")) if not stock_basic.empty else market, "pct_chg", ["ts_code", "name", "industry", "pct_chg", "amount"], 15, asc=False),
            "losers": top_records(market.merge(stock_basic[["ts_code", "name", "industry"]], on="ts_code", how="left", suffixes=("", "_sb")) if not stock_basic.empty else market, "pct_chg", ["ts_code", "name", "industry", "pct_chg", "amount"], 15, asc=True),
        },
        "top_list_rows": int(len(top_list)),
        "top_inst_rows": int(len(top_inst)),
        "forecast_rows_ann_date": int(len(forecast)),
        "data_quality": {
            "daily_rows": int(len(daily)),
            "daily_basic_rows": int(len(basic)),
            "stock_basic_rows": int(len(stock_basic)),
            "moneyflow_rows": int(len(moneyflow)),
            "hsgt_rows": int(len(hsgt)),
            "errors": errors,
            "permission_fallbacks": build_permission_fallbacks(errors),
        },
    }

    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"a_share_snapshot_{base_date}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(out)
    return out


def send_feishu(report_path: Path) -> None:
    url, keyword = get_feishu_config()
    if not url:
        raise RuntimeError("FEISHU_WEBHOOK_URL missing")
    text = report_path.read_text(encoding="utf-8")
    if "A股" not in text:
        raise RuntimeError("Feishu keyword guard failed: report must include A股")
    if keyword and keyword not in text:
        raise RuntimeError("Feishu configured keyword missing from report body")
    payload = json.dumps({"msg_type": "text", "content": {"text": text}}, ensure_ascii=False).encode("utf-8")
    req = request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    ssl_verify = "default"
    try:
        with request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except error.URLError as exc:
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            raise
        ssl_verify = "disabled_after_cert_error"
        context = ssl._create_unverified_context()
        with request.urlopen(req, timeout=20, context=context) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(body)
    except Exception:
        parsed = {"raw": body[:200]}
    print(json.dumps({"status": "sent", "ssl_verify": ssl_verify, "response": parsed}, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect")
    send = sub.add_parser("send")
    send.add_argument("report_path")
    args = parser.parse_args()

    if args.cmd == "collect":
        collect_snapshot()
    elif args.cmd == "send":
        send_feishu(Path(args.report_path))


if __name__ == "__main__":
    main()
