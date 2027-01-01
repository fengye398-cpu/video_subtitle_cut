"""学习时长统计：按天、按影片累计，全局保存。"""
from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from config.user_paths import settings_path

STATS_PATH = settings_path("learning_stats.json")

DATA_VERSION = 3
DEFAULT_IDLE_MINUTES = 3
MIN_IDLE_MINUTES = 1
MAX_IDLE_MINUTES = 60
# 兼容旧代码里可能引用过的常量；实际计时使用 LearningStats.idle_seconds。
IDLE_SECONDS = DEFAULT_IDLE_MINUTES * 60

MAX_STEP_SECONDS = 5
SAVE_EVERY_SECONDS = 30
MAX_SESSIONS = 1000


def format_duration(seconds, compact=False):
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        total = 0
    if compact:
        if total < 60:
            return f"{total}秒"
        minutes = total // 60
        if minutes < 60:
            return f"{minutes}分钟"
        h, m = divmod(minutes, 60)
        return f"{h}小时{m:02d}分" if m else f"{h}小时"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_hm(seconds):
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        total = 0
    h, rem = divmod(total, 3600)
    m = rem // 60
    if h:
        return f"{h} 小时 {m} 分"
    if m:
        return f"{m} 分钟"
    return f"{total} 秒"


def _clamp_idle_minutes(value):
    try:
        value = int(round(float(value)))
    except (TypeError, ValueError):
        value = DEFAULT_IDLE_MINUTES
    return max(MIN_IDLE_MINUTES, min(MAX_IDLE_MINUTES, value))


class LearningStats:
    def __init__(self, path=None, idle_minutes=None):
        self.path = Path(path) if path else STATS_PATH
        self.days = {}
        self.sessions = []
        self.videos = {}
        self.idle_minutes = _clamp_idle_minutes(idle_minutes)
        self.idle_seconds = self.idle_minutes * 60
        self.video_key = ''
        self.video_name = ''
        self.video_lang = ''
        self.media_ready = False
        self._session_start_mono = None
        self._session_start_wall = None
        self._session_seconds = 0.0
        self._last_tick = time.monotonic()
        self._last_activity = self._last_tick
        self._last_save = self._last_tick
        self._load()

    def _clear(self):
        self.days = {}
        self.sessions = []
        self.videos = {}

    def _discard_legacy(self):
        """旧版本统计不再迁移；按用户要求直接清空。"""
        self._clear()
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError:
            pass

    def _load(self):
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                self._discard_legacy()
                return
            try:
                version = int(data.get('version') or 0)
            except (TypeError, ValueError):
                version = 0
            if version != DATA_VERSION:
                self._discard_legacy()
                return
            raw_days = data.get('days')
            if isinstance(raw_days, dict):
                for k, v in raw_days.items():
                    try:
                        self.days[str(k)[:10]] = max(0, int(float(v)))
                    except (TypeError, ValueError):
                        continue
            raw_sessions = data.get('sessions')
            if isinstance(raw_sessions, list):
                for item in raw_sessions[-MAX_SESSIONS:]:
                    if not isinstance(item, dict):
                        continue
                    try:
                        sec = max(0, int(float(item.get('seconds'))))
                    except (TypeError, ValueError):
                        continue
                    if sec <= 0:
                        continue
                    self.sessions.append({
                        'start': str(item.get('start') or ''),
                        'end': str(item.get('end') or ''),
                        'seconds': sec,
                        'video_key': str(item.get('video_key') or ''),
                        'video_name': str(item.get('video_name') or ''),
                    })
            raw_videos = data.get('videos')
            if isinstance(raw_videos, dict):
                for key, item in raw_videos.items():
                    if not isinstance(item, dict):
                        continue
                    try:
                        sec = max(0, int(float(item.get('seconds') or 0)))
                    except (TypeError, ValueError):
                        sec = 0
                    days = {}
                    raw_video_days = item.get('days')
                    if isinstance(raw_video_days, dict):
                        for dk, dv in raw_video_days.items():
                            try:
                                days[str(dk)[:10]] = max(0, int(float(dv)))
                            except (TypeError, ValueError):
                                continue
                    if sec <= 0 and not days:
                        continue
                    self.videos[str(key)] = {
                        'name': str(item.get('name') or key),
                        'seconds': sec,
                        'days': days,
                        'last_study': str(item.get('last_study') or ''),
                        'lang': str(item.get('lang') or '').strip().lower(),
                    }
        except Exception:
            self._clear()

    def flush(self):
        tmp = str(self.path) + '.tmp'
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            videos = {}
            for key, item in self.videos.items():
                if not isinstance(item, dict):
                    continue
                sec = max(0, int(item.get('seconds') or 0))
                days = {
                    str(k): int(v) for k, v in (item.get('days') or {}).items()
                    if int(v) > 0
                }
                if sec <= 0 and not days:
                    continue
                videos[str(key)] = {
                    'name': str(item.get('name') or key),
                    'seconds': sec,
                    'days': days,
                    'last_study': str(item.get('last_study') or ''),
                    'lang': str(item.get('lang') or '').strip().lower(),
                }
            data = {
                'version': DATA_VERSION,
                'days': {k: int(v) for k, v in self.days.items() if int(v) > 0},
                'sessions': self.sessions[-MAX_SESSIONS:],
                'videos': videos,
            }
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            self._last_save = time.monotonic()
        except Exception:
            pass

    def set_idle_minutes(self, value):
        self.idle_minutes = _clamp_idle_minutes(value)
        self.idle_seconds = self.idle_minutes * 60
        return self.idle_minutes

    def set_target(self, key, name='', lang=''):
        """切换当前影片；切换时结算上一段会话，避免时长记到新影片。"""
        key = str(key or '')
        name = str(name or '')
        lang = str(lang or '').strip().lower()
        same_target = key == self.video_key and name == self.video_name
        if same_target and (not lang or lang == self.video_lang):
            return
        now = time.monotonic()
        if self._session_start_mono is not None:
            self._finish_session(now, add_remaining=True)
        if not same_target:
            self.video_lang = lang
        elif lang:
            self.video_lang = lang
        self.video_key = key
        self.video_name = name
    def set_media_ready(self, ready):
        """只有媒体真正加载成功后才允许开始会话。"""
        ready = bool(ready)
        if not ready and self._session_start_mono is not None:
            self._finish_session(time.monotonic(), add_remaining=True)
        self.media_ready = ready

    def touch(self, now=None):
        now = time.monotonic() if now is None else float(now)
        self._last_activity = now
        # 打开编辑器/加载媒体本身不算学习动作；必须有媒体且用户真的操作。
        if self.media_ready and self._session_start_mono is None:
            self._session_start_mono = now
            self._session_start_wall = datetime.now()
            self._session_seconds = 0.0
            self._last_tick = now

    def _start(self, now):
        self.touch(now)

    def _video_record(self):
        if not self.video_key:
            return None
        rec = self.videos.get(self.video_key)
        if rec is None:
            rec = {
                'name': self.video_name or self.video_key,
                'seconds': 0,
                'days': {},
                'last_study': '',
                'lang': str(self.video_lang or '').strip().lower(),
            }
            self.videos[self.video_key] = rec
        else:
            if self.video_name:
                rec['name'] = self.video_name
            if self.video_lang:
                rec['lang'] = str(self.video_lang or '').strip().lower()
        return rec
    def _add_seconds(self, seconds):
        seconds = max(0, int(round(seconds)))
        if seconds <= 0:
            return
        today = date.today().isoformat()
        self.days[today] = self.days.get(today, 0) + seconds
        rec = self._video_record()
        if rec is not None:
            rec['seconds'] = int(rec.get('seconds') or 0) + seconds
            rec.setdefault('days', {})
            rec['days'][today] = int(rec['days'].get(today) or 0) + seconds
            rec['last_study'] = datetime.now().isoformat(timespec='seconds')

    def _finish_session(self, now=None, add_remaining=True):
        if self._session_start_mono is None:
            return
        now = time.monotonic() if now is None else float(now)
        if add_remaining:
            delta = max(0.0, now - self._last_tick)
            if delta <= MAX_STEP_SECONDS:
                self._session_seconds += delta
                self._add_seconds(delta)
        sec = int(round(self._session_seconds))
        if sec > 0:
            item = {
                'start': self._session_start_wall.isoformat(timespec='seconds')
                         if self._session_start_wall else '',
                'end': datetime.now().isoformat(timespec='seconds'),
                'seconds': sec,
            }
            if self.video_key:
                item['video_key'] = self.video_key
                item['video_name'] = self.video_name
            self.sessions.append(item)
            self.sessions = self.sessions[-MAX_SESSIONS:]
        self._session_start_mono = None
        self._session_start_wall = None
        self._session_seconds = 0.0
        self._last_tick = now

    def tick(self, playing=False, allowed=True):
        now = time.monotonic()
        allowed = bool(allowed)
        if self._session_start_mono is None:
            # 会话由 media_ready + 用户第一次动作启动；单纯 playing
            # （例如打开后自动播放）不启动计时。
            self._last_tick = now
        else:
            active = allowed and (bool(playing) or
                                  (now - self._last_activity) <= self.idle_seconds)
            delta = max(0.0, now - self._last_tick)
            self._last_tick = now
            if active:
                if delta <= MAX_STEP_SECONDS:
                    self._session_seconds += delta
                    self._add_seconds(delta)
            elif (now - self._last_activity) > self.idle_seconds:
                self._finish_session(now, add_remaining=False)
        if now - self._last_save >= SAVE_EVERY_SECONDS:
            self.flush()

    def close(self):
        now = time.monotonic()
        self._finish_session(now, add_remaining=True)
        self.flush()

    def _discard_active_session(self):
        now = time.monotonic()
        self._session_start_mono = None
        self._session_start_wall = None
        self._session_seconds = 0.0
        self._last_tick = now
        self._last_activity = now

    def clear_all(self):
        """清空总时长、按影片记录和最近会话；取消当前会话后写入空数据。"""
        self._discard_active_session()
        self._clear()
        self.flush()

    def clear_video(self, key):
        """删除单部影片的累计，并同步从全局按天时长和会话中扣除。"""
        key = str(key or '')
        rec = self.videos.get(key)
        if not isinstance(rec, dict):
            return False
        if key == self.video_key and self._session_start_mono is not None:
            self._discard_active_session()
        raw_days = rec.get('days')
        if isinstance(raw_days, dict):
            for dk, dv in raw_days.items():
                try:
                    seconds = max(0, int(dv))
                except (TypeError, ValueError):
                    continue
                dk = str(dk)[:10]
                remaining = max(0, int(self.days.get(dk, 0)) - seconds)
                if remaining:
                    self.days[dk] = remaining
                else:
                    self.days.pop(dk, None)
        self.sessions = [
            item for item in self.sessions
            if str(item.get('video_key') or '') != key
        ]
        self.videos.pop(key, None)
        self.flush()
        return True

    def current_seconds(self):
        return max(0, int(round(self._session_seconds)))

    def today_seconds(self):
        return int(self.days.get(date.today().isoformat(), 0))

    def range_seconds(self, start_date, end_date=None):
        end_date = end_date or date.today()
        total = 0
        d = start_date
        while d <= end_date:
            total += int(self.days.get(d.isoformat(), 0))
            d += timedelta(days=1)
        return total

    def week_seconds(self):
        today = date.today()
        return self.range_seconds(today - timedelta(days=today.weekday()), today)

    def month_seconds(self):
        today = date.today()
        return self.range_seconds(today.replace(day=1), today)

    def year_seconds(self):
        today = date.today()
        return self.range_seconds(today.replace(month=1, day=1), today)

    def total_seconds(self):
        return sum(int(v) for v in self.days.values())

    def streak_days(self):
        d = date.today()
        if int(self.days.get(d.isoformat(), 0)) <= 0:
            d -= timedelta(days=1)
        count = 0
        while int(self.days.get(d.isoformat(), 0)) > 0:
            count += 1
            d -= timedelta(days=1)
        return count

    def last_sessions(self, limit=8):
        return list(reversed(self.sessions[-limit:]))

    def video_rows(self):
        """按累计学习时长降序返回影片记录。"""
        rows = []
        for key, item in self.videos.items():
            if not isinstance(item, dict):
                continue
            try:
                seconds = max(0, int(item.get('seconds') or 0))
            except (TypeError, ValueError):
                seconds = 0
            if seconds <= 0:
                continue
            days = item.get('days') if isinstance(item.get('days'), dict) else {}
            rows.append({
                'key': str(key),
                'name': str(item.get('name') or key),
                'seconds': seconds,
                'today': max(0, int(days.get(date.today().isoformat(), 0) or 0)),
                'last_study': str(item.get('last_study') or ''),
                'lang': str(item.get('lang') or '').strip().lower(),
            })
        rows.sort(key=lambda row: (-row['seconds'], row['name'].lower()))
        return rows


    def language_rows(self):
        """按影片累计语言聚合；旧版本数据已由版本升级清除。"""
        buckets = {}
        for row in self.video_rows():
            lang = str(row.get('lang') or '').strip().lower()
            item = buckets.setdefault(lang, {
                'lang': lang,
                'seconds': 0,
                'today': 0,
                'videos': 0,
            })
            item['seconds'] += int(row.get('seconds') or 0)
            item['today'] += int(row.get('today') or 0)
            item['videos'] += 1
        return sorted(
            buckets.values(),
            key=lambda item: (-item['seconds'], -item['today'], item['lang']),
        )
