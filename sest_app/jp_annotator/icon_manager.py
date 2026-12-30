# -*- coding: utf-8 -*-
"""Headless icon stubs: the annotator worker never creates a GUI."""


def set_window_icon(*args, **kwargs):
    return None


def get_icon_path(*args, **kwargs):
    return ''


class IconManager:
    def __init__(self):
        self.icon_path = ''

    def get_resource_path(self, relative_path):
        return relative_path
