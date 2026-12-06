"""Prompt template loader for AI stock analysis.

Templates are plain .txt files using Python str.format() placeholders
(e.g. {name}, {code}).  No Jinja2 dependency required.
"""
import os

_TEMPLATE_DIR = os.path.dirname(os.path.abspath(__file__))
_cache: dict = {}


def load_template(name: str) -> str:
    """Load a prompt template by name (without extension)."""
    if name in _cache:
        return _cache[name]
    path = os.path.join(_TEMPLATE_DIR, f'{name}.txt')
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            _cache[name] = f.read()
            return _cache[name]
    return ''


def render_template(template_name: str, **kwargs) -> str:
    """Load and render a template with variables."""
    template = load_template(template_name)
    return template.format(**kwargs)
