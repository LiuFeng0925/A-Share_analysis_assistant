from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from a_share_radar.domain.indicators import (
    BandPosition,
    BandQuality,
    BandRunState,
    BandVolatility,
    BbiBollCalculation,
    BbiBollPoint,
    BbiBollSummary,
    BbiBollTag,
    BbiBollTagType,
    BbiDirection,
    BbiStructure,
    BollCalculation,
    BollPoint,
    BollSummary,
    BollTag,
    BollTagType,
)
from a_share_radar.domain.models import Market, Stock

SHANGHAI = ZoneInfo("Asia/Shanghai")
MARKET_TIME = datetime(2026, 8, 8, 15, 0, tzinfo=SHANGHAI)
CALCULATED_AT = datetime(2026, 8, 8, 15, 5, tzinfo=SHANGHAI)


def boll_calculation(*, period: str = "1d", tags: bool = True) -> BollCalculation:
    point = BollPoint(
        market=Market.SH,
        code="600519",
        period=period,
        bar_time=MARKET_TIME,
        middle=100.0,
        upper=110.0,
        lower=90.0,
        bandwidth=0.2,
        percent_b=1.1,
        position=BandPosition.ABOVE_UPPER,
        volatility=BandVolatility.UPWARD_EXPANSION,
        run_state=BandRunState.UPPER,
        is_intraday=False,
        quality=BandQuality.OK,
    )
    tag_values = (
        BollTag(
            market=Market.SH,
            code="600519",
            period=period,
            tag_type=BollTagType.UPPER_BREAKOUT,
            tag_time=MARKET_TIME,
            is_intraday=False,
            recent_days=0,
            quality=BandQuality.OK,
        ),
        BollTag(
            market=Market.SH,
            code="600519",
            period=period,
            tag_type=BollTagType.UPWARD_EXPANSION,
            tag_time=MARKET_TIME,
            is_intraday=False,
            recent_days=0,
            quality=BandQuality.OK,
        ),
    ) if tags else ()
    return BollCalculation(
        summary=BollSummary(
            market=Market.SH,
            code="600519",
            period=period,
            calculated_at=CALCULATED_AT,
            market_time=MARKET_TIME,
            middle=point.middle,
            upper=point.upper,
            lower=point.lower,
            bandwidth=point.bandwidth,
            percent_b=point.percent_b,
            position=point.position,
            volatility=point.volatility,
            run_state=point.run_state,
            status="ready",
            is_intraday=False,
            quality=BandQuality.OK,
        ),
        points=(point,),
        tags=tag_values,
    )


def bbiboll_calculation(*, period: str = "1d") -> BbiBollCalculation:
    point = BbiBollPoint(
        market=Market.SH,
        code="600519",
        period=period,
        bar_time=MARKET_TIME,
        middle=101.0,
        upper=113.0,
        lower=89.0,
        bandwidth=0.2376,
        percent_b=0.75,
        position=BandPosition.MIDDLE_TO_UPPER,
        volatility=BandVolatility.LOW_SQUEEZE,
        run_state=BandRunState.NORMAL,
        middle_direction=BbiDirection.RISING,
        structure=BbiStructure.BULLISH,
        is_intraday=False,
        quality=BandQuality.OK,
    )
    tag = BbiBollTag(
        market=Market.SH,
        code="600519",
        period=period,
        tag_type=BbiBollTagType.SQUEEZE_BULLISH_ABOVE,
        tag_time=MARKET_TIME,
        is_intraday=False,
        recent_days=0,
        quality=BandQuality.OK,
    )
    return BbiBollCalculation(
        summary=BbiBollSummary(
            market=Market.SH,
            code="600519",
            period=period,
            calculated_at=CALCULATED_AT,
            market_time=MARKET_TIME,
            middle=point.middle,
            upper=point.upper,
            lower=point.lower,
            bandwidth=point.bandwidth,
            percent_b=point.percent_b,
            position=point.position,
            volatility=point.volatility,
            run_state=point.run_state,
            middle_direction=point.middle_direction,
            structure=point.structure,
            status="ready",
            is_intraday=False,
            quality=BandQuality.OK,
        ),
        points=(point,),
        tags=(tag,),
    )


def with_boll_identity(
    code: str,
    *,
    tag_type: BollTagType = BollTagType.UPPER_BREAKOUT,
    recent_days: int = 0,
    quality: BandQuality = BandQuality.OK,
) -> BollCalculation:
    calculation = boll_calculation()
    point = replace(calculation.points[0], code=code, quality=quality)
    tag = replace(
        calculation.tags[0],
        code=code,
        tag_type=tag_type,
        recent_days=recent_days,
        quality=quality,
    )
    return replace(
        calculation,
        summary=replace(calculation.summary, code=code, quality=quality),
        points=(point,),
        tags=(tag,),
    )


def with_bbiboll_identity(
    code: str,
    *,
    structure: BbiStructure = BbiStructure.BULLISH,
    recent_days: int = 0,
    quality: BandQuality = BandQuality.OK,
) -> BbiBollCalculation:
    calculation = bbiboll_calculation()
    point = replace(
        calculation.points[0], code=code, structure=structure, quality=quality
    )
    tag = replace(
        calculation.tags[0], code=code, recent_days=recent_days, quality=quality
    )
    return replace(
        calculation,
        summary=replace(
            calculation.summary, code=code, structure=structure, quality=quality
        ),
        points=(point,),
        tags=(tag,),
    )


def test_repository_原子保存并读回BOLL摘要序列和多个同柱标签(repository):
    calculation = boll_calculation(period="30m")

    repository.upsert_boll(calculation)

    assert repository.get_boll(Market.SH, "600519", "30m") == calculation


def test_repository_BOLL重算删除已经消失的标签但不影响其他周期(repository):
    minute = boll_calculation(period="30m")
    daily = boll_calculation(period="1d")
    repository.upsert_boll(minute)
    repository.upsert_boll(daily)

    without_tags = replace(minute, tags=())
    repository.upsert_boll(without_tags)

    assert repository.get_boll(Market.SH, "600519", "30m") == without_tags
    assert repository.get_boll(Market.SH, "600519", "1d") == daily


def test_repository_独立保存并读回BBIBOLL结构与形态(repository):
    calculation = bbiboll_calculation(period="60m")

    repository.upsert_bbiboll(calculation)

    assert repository.get_bbiboll(Market.SH, "600519", "60m") == calculation


def test_list_stocks_BOLL同组标签为或且跨BBIBOLL组为且(repository):
    repository.upsert_stocks(
        [
            Stock("600519", Market.SH, "贵州茅台"),
            Stock("601318", Market.SH, "中国平安"),
            Stock("600036", Market.SH, "招商银行"),
        ]
    )
    repository.upsert_boll(with_boll_identity("600519"))
    repository.upsert_bbiboll(with_bbiboll_identity("600519"))
    repository.upsert_boll(
        with_boll_identity(
            "601318", tag_type=BollTagType.LOWER_BREAKDOWN, recent_days=4
        )
    )
    repository.upsert_bbiboll(
        with_bbiboll_identity("601318", structure=BbiStructure.BEARISH, recent_days=4)
    )
    repository.upsert_boll(with_boll_identity("600036", quality=BandQuality.ERROR))
    repository.upsert_bbiboll(with_bbiboll_identity("600036", quality=BandQuality.ERROR))

    page = repository.list_stocks(
        None,
        None,
        "code",
        "asc",
        1,
        50,
        boll_tags=["upper_breakout", "upward_expansion"],
        boll_position="above_upper",
        boll_recent_window="3d",
        bbiboll_patterns=["squeeze_bullish_above"],
        bbiboll_structure="bullish",
        bbiboll_recent_window="3d",
    )

    assert [item.code for item in page.items] == ["600519"]
    assert page.items[0].boll_position is BandPosition.ABOVE_UPPER
    assert page.items[0].bbiboll_structure is BbiStructure.BULLISH
    assert page.items[0].boll_quality is BandQuality.OK


def test_list_stocks_布林筛选拒绝负交易日距离和错误质量(repository):
    repository.upsert_stocks(
        [Stock("600519", Market.SH, "贵州茅台"), Stock("601318", Market.SH, "中国平安")]
    )
    repository.upsert_boll(with_boll_identity("600519", recent_days=-1))
    repository.upsert_boll(with_boll_identity("601318", quality=BandQuality.ERROR))

    page = repository.list_stocks(
        None,
        None,
        "code",
        "asc",
        1,
        50,
        boll_tags=["upper_breakout"],
        boll_recent_window="today",
    )

    assert page.total == 0
