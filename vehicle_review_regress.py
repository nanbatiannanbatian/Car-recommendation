# -*- coding: utf-8 -*-
"""CLI 兼容入口：实现已迁到 modules/regress/vehicle_review_regress.py。

薄壳只做 runpy 转发，不含业务逻辑（见 MODULES.md《根目录薄壳》）。
"""
import runpy

if __name__ == "__main__":
    runpy.run_module("modules.regress.vehicle_review_regress", run_name="__main__", alter_sys=True)
