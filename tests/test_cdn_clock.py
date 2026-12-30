"""CDN price-cache refresh. The monthly 200MA book does not use the US clock."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.backtester.regime_clock import MODE_TARGETED, classify_regimes


class CdnCacheRefreshTests(unittest.TestCase):
    def test_missing_or_stale_cache_refreshes_and_same_day_does_not(self):
        from scripts.run_cdn_backtest import cdn_prices_need_refresh

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cdn_price_data.csv'
            self.assertTrue(cdn_prices_need_refresh(path, today='2026-11-01', force=False))
            idx = pd.bdate_range('2026-08-03', '2026-09-18')
            cols = {
                'XIU.TO': range(len(idx)),
                'VFV.TO': range(len(idx)),
                'CGL-C.TO': range(len(idx)),
                'CBIL.TO': range(len(idx)),
                'CMR.TO': range(len(idx)),
            }
            pd.DataFrame(cols, index=idx).to_csv(path)
            self.assertTrue(cdn_prices_need_refresh(path, today='2026-11-01', force=False))
            self.assertFalse(cdn_prices_need_refresh(path, today='2026-09-18', force=False))
            self.assertTrue(cdn_prices_need_refresh(path, today='2026-09-18', force=True))

    def test_cache_without_the_new_universe_refreshes(self):
        from scripts.run_cdn_backtest import cdn_prices_need_refresh

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cdn_price_data.csv'
            idx = pd.bdate_range('2026-09-01', '2026-09-18')
            pd.DataFrame({'ZQQ.TO': range(len(idx))}, index=idx).to_csv(path)
            self.assertTrue(cdn_prices_need_refresh(path, today='2026-09-18', force=False))


class UsClockUntouchedTests(unittest.TestCase):
    def test_us_default_momentum_stays_spy(self):
        """Adding VFV.TO beside SPY does not move the US clock."""
        index = pd.bdate_range("2012-01-02", "2014-06-28")
        spy = pd.Series(100.0, index=index)
        spy.iloc[-252:] = 80.0
        vfv = pd.Series(100.0 * (1.001 ** pd.Series(range(len(index)), index=index)), index=index)
        prices = pd.DataFrame({"SPY": spy, "VFV.TO": vfv})
        vix = pd.Series(14.0, index=index)
        cpi = pd.Series(100.0, index=pd.date_range("2010-01-01", "2014-06-01", freq="MS"))
        gdp = pd.Series(0.2, index=pd.date_range("2010-01-01", "2014-06-01", freq="QS"))
        macro = {"vix": vix, "cpi": cpi, "gdp": gdp}

        default, _, info = classify_regimes(macro, prices, mode=MODE_TARGETED)
        via_spy, _, _ = classify_regimes(macro, prices, mode=MODE_TARGETED, momentum_column="SPY")
        via_vfv, _, vfv_info = classify_regimes(
            macro, prices, mode=MODE_TARGETED, momentum_column="VFV.TO",
        )
        self.assertEqual(info["momentum_column"], "SPY")
        self.assertTrue(default["regime"].equals(via_spy["regime"]))
        both = default.merge(via_vfv, on="date", suffixes=("_spy", "_vfv"))
        self.assertGreater((both["regime_spy"] != both["regime_vfv"]).sum(), 0)
        self.assertEqual(vfv_info["momentum_column"], "VFV.TO")


if __name__ == "__main__":
    unittest.main()
