# -*- coding: utf-8 -*-
"""本地数据接口：从内存 DataFrame 池喂数据给 chan.py 缠论引擎。

通过 custom:LocalAPI.LocalStockAPI 数据源标记被 CChan 动态加载。
外部模块（backend/services/chan_service.py）先设置 _DF_POOL[code] = DataFrame。
"""
from Common.CEnum import DATA_FIELD, KL_TYPE
from Common.CTime import CTime
from KLine.KLine_Unit import CKLine_Unit

from .CommonStockAPI import CCommonStockApi


class LocalStockAPI(CCommonStockApi):
    # 内存数据池：code -> DataFrame（date/open/high/low/close/volume）
    _DF_POOL = {}

    def __init__(self, code, k_type=KL_TYPE.K_DAY, begin_date=None, end_date=None, autype=None):
        super().__init__(code, k_type, begin_date, end_date, autype)

    def get_kl_data(self):
        df = self._DF_POOL.get(self.code)
        if df is None:
            return
        for _, r in df.iterrows():
            time_str = str(r.get('date', ''))[:19]
            try:
                year = int(time_str[:4])
                month = int(time_str[5:7])
                day = int(time_str[8:10])
                hour = int(time_str[11:13]) if len(time_str) > 10 else 0
                minute = int(time_str[14:16]) if len(time_str) > 10 else 0
            except (ValueError, IndexError):
                continue
            kl_dict = {
                DATA_FIELD.FIELD_TIME: CTime(year, month, day, hour, minute, auto=False),
                DATA_FIELD.FIELD_OPEN: float(r['open']),
                DATA_FIELD.FIELD_CLOSE: float(r['close']),
                DATA_FIELD.FIELD_HIGH: float(r['high']),
                DATA_FIELD.FIELD_LOW: float(r['low']),
                DATA_FIELD.FIELD_VOLUME: float(r.get('volume', 0) or 0),
            }
            yield CKLine_Unit(kl_dict)

    def SetBasciInfo(self):
        pass

    @classmethod
    def do_init(cls):
        pass

    @classmethod
    def do_close(cls):
        pass
