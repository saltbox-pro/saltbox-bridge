#! /usr/bin/env python3
# ruff: ignore[missing-required-import]

"""
Salt.Box Master helper script to render configs with Jinja

envsubst like interface, but with lower-case variables in a template.

  $ jinja_render.py 'VAR_NAME' < my.conf.j2 > my.conf

replaces `{{ var_name}}` in stdin text.
"""

import os
import sys
from typing import Any

import jinja2


def render(data: str, vars: dict[str, str]) -> str:
    tpl = jinja2.Template(data, undefined=jinja2.StrictUndefined)
    return tpl.render(**vars)  # type: ignore[no-any-return]


def get_vars(args: list[str]) -> dict[str, Any]:
    result = {}
    flat_args = [name for arg in args[1:] for name in arg.split()]
    for arg in flat_args:
        env_name = arg.lstrip('$')
        var_name = env_name.lower()
        result[var_name] = os.environ.get(env_name)
        if result[var_name] is None:
            dosa = f'Missing environment variable `{env_name}`'
            raise ValueError(dosa)
    return result


def main() -> None:
    data = sys.stdin.read()
    vars = get_vars(sys.argv)
    try:
        print(render(data, vars=vars))
    except jinja2.exceptions.UndefinedError as err:
        dosa = f'Jinja: {err}'
        raise ValueError(dosa) from None


if __name__ == '__main__':
    try:
        main()
    except Exception as err:
        print('\n', err, '\n', file=sys.stderr)
        sys.exit(1)
