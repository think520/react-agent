"""Capabilities intentionally exposed by the learning-focused Web/Desktop runtime."""

WEB_SKILL_NAMES = frozenset({
    "course-learning",
    "deep-reading",
    "study-loop",
    "exam-prep",
    # W1 E10: persona 载体 —— 进白名单后在设置页可见，默认关闭、按需开启。
    "socratic-persona",
})

DEFAULT_ENABLED_WEB_SKILLS = frozenset({
    "course-learning",
    "deep-reading",
    "study-loop",
    "exam-prep",
})
