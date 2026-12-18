"""预设与界面状态的持久化（单个 JSON 文件，人可读、可手工编辑）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..paths import presets_path, settings_path

SCHEMA_VERSION = 1


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


class PresetStore:
    """串口参数预设集合：{名称: {config, display, send}}。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or presets_path()
        self._data: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw = json.load(fh)
            presets = raw.get("presets", {})
            if isinstance(presets, dict):
                self._data = {str(k): v for k, v in presets.items() if isinstance(v, dict)}
        except FileNotFoundError:
            self._data = {}
        except (OSError, json.JSONDecodeError, ValueError):
            # 配置损坏不应阻断启动，直接当作空集合
            self._data = {}

    def save(self) -> None:
        _atomic_write(
            self.path,
            {"version": SCHEMA_VERSION, "presets": self._data},
        )

    def names(self) -> list[str]:
        return sorted(self._data.keys(), key=str.lower)

    def get(self, name: str) -> dict[str, Any] | None:
        return self._data.get(name)

    def put(self, name: str, payload: dict[str, Any]) -> None:
        self._data[name] = payload
        self.save()

    def remove(self, name: str) -> None:
        if name in self._data:
            del self._data[name]
            self.save()


class SettingsStore:
    """上次会话的参数与界面偏好，退出时写、启动时读。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or settings_path()
        self.data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                self.data = raw
        except (OSError, json.JSONDecodeError, ValueError):
            self.data = {}

    def save(self) -> None:
        try:
            _atomic_write(self.path, self.data)
        except OSError:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
