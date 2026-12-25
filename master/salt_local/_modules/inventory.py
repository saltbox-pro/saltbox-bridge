# Copyright 2025-2026 Anton Karmanov

# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at

#     http://www.apache.org/licenses/LICENSE-2.0

# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# Requires python>=3.7 (for elder minions)


from __future__ import annotations

import logging
import os
import subprocess  # __salt__['cmd.run']() may gives encoding issues on W***s
import sys
from collections.abc import Generator
from pathlib import Path

if sys.version_info >= (3, 9):
    from collections.abc import Iterable
else:
    from typing import Iterable

from typing import Any, ClassVar
from xml.etree import ElementTree

from salt.exceptions import (  # type: ignore[import-untyped]
    CommandExecutionError,
    CommandNotFoundError,
    SaltException,
    SaltInvocationError,
)

logger = logging.getLogger(__name__)

__grains__: dict[str, Any]


# GLPI Agent has also:
#   - 'envs'
#   - 'operatingsystem' (has nested TZ, read by the transformations)
#   - 'processes'
CATEGORIES = (
    'batteries',
    'bios',
    'controllers',
    'cpus',
    'drives',
    'hardware',
    'inputs',
    'local_groups',
    'local_users',
    'memories',
    'monitors',
    'networks',
    'printers',
    'slots',
    'softwares',
    'sounds',
    'storages',
    'usbdevices',
    'videos',
    'virtualmachines',
)

CATEGORY_LIST_SEPARATOR = ','
LOCAL_GROUPS_MEMBERS_SEPARATOR = ','

# The only supported agent is GLPI Agent installed by the Salt.Box
# inventory states: the AppImage manual install on GNU/Linux puts binding
# scripts to /usr/local/bin, the winrepo-ng MSI installs to Program Files.
# Agents from arbitrary PATH locations are intentionally ignored: the
# collection relies on the version Salt.Box delivers.
GNU_LINUX_AGENT_BINS: tuple[str, ...] = ('/usr/local/bin/glpi-inventory',)


# Plain class because @dataclass may throw error on some Python versions because of Salt loader
class Field:  # ruff: ignore[class-as-data-structure]
    def __init__(self, name: str, value: Any) -> None:
        self.name = name
        self.value = value


class TransformationBase:
    """
    Inventory data fields transformations to make data consistent between agents.

    In base class it is possible to transform data for any agent including selective
    operations due to TransformationBase.agent. Subclasses are selective to its' agents.
    """

    _NON_CATEGORY_FIELDS: ClassVar = {'InputData', 'process', 'load', 'get_fields'}

    def __init_subclass__(cls, **kwargs: dict[str, Any]) -> None:
        super().__init_subclass__(**kwargs)
        # Check names of transform methods to match category
        for member in dir(cls):
            if not member.startswith('_') and member not in cls._NON_CATEGORY_FIELDS and member not in CATEGORIES:
                msg = f'{cls.__name__}.{member} name does not match any category'
                raise SaltException(msg)

    InputData = Iterable[Field]

    def __init__(self) -> None:
        self._sections: dict[str, list[ElementTree.Element]] = {}

    def load(self, content: ElementTree.Element) -> None:
        self._sections = {}
        for section in content:
            self._sections.setdefault(section.tag.lower(), []).append(section)

    def get_fields(self, category: str) -> list[dict[str, str]]:
        return [
            {child.tag.lower(): child.text or '' for child in section}
            for section in self._sections.get(category, [])
        ]

    def process(self, category: str) -> list[dict[str, Any]]:
        fun = getattr(self, category, self._data_to_dict)
        return [
            fun([Field(name=child.tag.lower(), value=child.text or '') for child in section])
            for section in self._sections.get(category, [])
        ]

    @staticmethod
    def _data_to_dict(data: InputData) -> dict[str, Any]:
        return {f.name: f.value for f in data}

    @staticmethod
    def _rename_fields(data: InputData, mapping: dict[str, str]) -> Generator[Field]:
        for field in data:
            new_name = mapping.get(field.name)
            if new_name is not None:
                field.name = new_name
            yield field


class GlpiAgentTransformations(TransformationBase):
    _ARCH_ALIASES: ClassVar[dict[str, str]] = {
        '64-bit': 'x86_64',
        '32-bit': 'x86',
        'amd64': 'x86_64',
        'x64': 'x86_64',
        'x86_64': 'x86_64',
        'x86': 'x86',
    }

    def _os_info(self) -> dict[str, str]:
        sections = self.get_fields('operatingsystem')
        return sections[0] if sections else {}

    def hardware(self, data: TransformationBase.InputData) -> dict[str, Any]:
        result = self._data_to_dict(data)
        os_info = self._os_info()
        if os_info:
            osname = os_info.get('full_name') or os_info.get('name')
            osversion = os_info.get('version') or os_info.get('kernel_version')
            if osname and not result.get('osname'):
                result['osname'] = osname
            if osversion and not result.get('osversion'):
                result['osversion'] = osversion
        return result

    def controllers(self, data: TransformationBase.InputData) -> dict[str, Any]:
        map = self._data_to_dict(data)

        manufacturer = map.get('manufacturer')
        caption = map.get('caption')
        map['manufacturer'] = ' '.join(str(item) for item in (manufacturer, caption,) if item)

        vid = map.get('vendorid')
        pid = map.get('productid')
        map['pciid'] = ':'.join(str(item) for item in (vid, pid,) if item)

        return map

    def cpus(self, data: TransformationBase.InputData) -> dict[str, Any]:
        renamed = self._rename_fields(
            data=data,
            mapping={
                'arch': 'cpuarch',
                'core': 'cores',
                'name': 'type',
                'thread': 'threads',
            }
        )

        result = self._data_to_dict(renamed)
        if not result.get('cpuarch'):
            arch = self._os_info().get('arch') or globals().get('__grains__', {}).get('cpuarch')
            if arch:
                result['cpuarch'] = self._ARCH_ALIASES.get(arch.lower(), arch)
        return result

    def local_groups(self, data: TransformationBase.InputData) -> dict[str, Any]:
        result = {}
        members = []
        for field in data:
            if field.name == 'id':  # Bad model field
                result['gid'] = field.value
            elif field.name == 'member':
                members.append(field.value)
            else:
                result[field.name] = field.value
        members.sort()
        result['members'] = LOCAL_GROUPS_MEMBERS_SEPARATOR.join(members)
        return result

    def local_users(self, data: TransformationBase.InputData) -> dict[str, Any]:
        renamed = self._rename_fields(data=data, mapping={'id': 'uid'})
        result = self._data_to_dict(renamed)
        if not result.get('login') and result.get('name'):
            result['login'] = result['name']
        return result

    def networks(self, data: TransformationBase.InputData) -> dict[str, Any]:
        result = self._data_to_dict(data)

        speed = result.get('speed')
        if speed is not None:
            speed = int(speed)
            if abs(speed) >= 1000:
                speed_str = f'{speed // 1000} Gbps'
            else:
                speed_str = f'{speed} Mbps'
            result['speed'] = speed_str

        ipaddress6 = result.pop('ipaddress6', None)
        if not result.get('ipaddress') and ipaddress6 is not None:
            result['ipaddress'] = ipaddress6
            result['ipmask'] = result.pop('ipmask6', '')
            result['ipsubnet'] = result.pop('ipsubnet6', '')

        return result


def _validate_categories(categories: Iterable[str]) -> Iterable[str]:
    for cat in categories:
        if cat not in CATEGORIES:
            msg = f'Unsupported category {cat}, use available_categories() to check supported'
            raise SaltInvocationError(msg)
    return categories


def _inventory_to_dict(
    data: str,
    transformations: type[TransformationBase],
    categories: Iterable[str] = CATEGORIES,
) -> dict[str, Any]:
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as err:
        raise SaltException(err) from err

    xpath = 'CONTENT'
    content = root.find(xpath)
    if content is None:
        msg = f'Not found {xpath} tag in agent output'
        raise SaltException(msg)

    tx = transformations()
    tx.load(content)
    return {category: tx.process(category) for category in categories}


class InventoryAgent:
    def __init__(
        self,
        bin: str,
        inventory_args: list[str],
        transformations: type[TransformationBase],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.bin = bin
        self.inventory_args = inventory_args
        self.transformations = transformations
        self.cwd = cwd
        self.env = env
        self.inventory_cmd = self.bin, *self.inventory_args


def _windows_program_dirs() -> list[Path]:
    program_dirs = dict.fromkeys(
        os.environ.get(key) for key in ('ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)')
    )
    return [Path(directory) for directory in program_dirs if directory]


def _with_bin_dir_in_path(bin_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env['PATH'] = os.pathsep.join(part for part in (str(bin_dir), env.get('PATH', '')) if part)
    return env


def _glpi_windows_agents_lookup() -> list[InventoryAgent]:
    agents: list[InventoryAgent] = []
    seen: set[Path] = set()
    for program_dir in _windows_program_dirs():
        bin_dir = program_dir / 'GLPI-Agent' / 'perl' / 'bin'
        if not (bin_dir / 'glpi-inventory').is_file():
            continue
        for exe_name in ('glpi-agent.exe', 'perl.exe'):
            exe = bin_dir / exe_name
            if exe.is_file():
                if bin_dir in seen:
                    break
                seen.add(bin_dir)
                agents.append(
                    InventoryAgent(
                        bin=str(exe),
                        inventory_args=[str(bin_dir / 'glpi-inventory'), '--scan-homedirs'],
                        transformations=GlpiAgentTransformations,
                        env=_with_bin_dir_in_path(bin_dir),
                    )
                )
                break
    return agents


def _get_known_agents() -> list[InventoryAgent]:
    if __grains__['kernel'].lower() == 'windows':
        return _glpi_windows_agents_lookup()

    return [
        InventoryAgent(
            bin=bin_path,
            inventory_args=['--scan-homedirs'],
            transformations=GlpiAgentTransformations,
        )
        for bin_path in GNU_LINUX_AGENT_BINS
    ]


def _lookup_inventory_agent() -> InventoryAgent:
    known_agents = _get_known_agents()
    for agent in known_agents:
        if Path(agent.bin).is_file():
            logger.info('Using %s', agent.bin)
            return agent
    else:
        paths = tuple(agent.bin for agent in known_agents)
        msg = (
            f'GLPI Agent is not installed in the expected locations {paths}, '
            'apply the inventory state (mods=inventory) first'
        )
        raise CommandNotFoundError(msg)


def agent_bin() -> str:
    """
    Which agent executable file will be used to collect the data by inventory.get

    CLI Example:

    .. code-block:: bash

        salt '*' inventory.agent_bin
    """
    return _lookup_inventory_agent().bin


def agent_present() -> bool:
    """Return whether a supported inventory agent is available."""
    try:
        agent_bin()
    except CommandNotFoundError:
        return False
    return True


def get(only: str = '', exclude: str = '') -> dict[str, Any]:
    """
    Get inventory data

    only
        list of categories to return. All available if empty.
        See avaliable with `inventory.available_categories`.

    exclude
        Exclude specified categories from return. Affects `only` list.

    CLI Example:

    .. code-block:: bash

        salt '*' inventory.get exclude='softwares,bios'
    """
    if only:
        only_set = set(_validate_categories(only.split(CATEGORY_LIST_SEPARATOR)))
        categories = only_set
    else:
        categories = set(CATEGORIES)

    if exclude:
        exclude_set = set(_validate_categories(exclude.split(CATEGORY_LIST_SEPARATOR)))
        categories -= exclude_set

    agent = _lookup_inventory_agent()
    try:
        result = subprocess.run(
            agent.inventory_cmd,
            cwd=agent.cwd,
            env=agent.env,
            capture_output=True,
            check=True,
        )
    except subprocess.CalledProcessError as err:
        cmd_str = ' '.join(agent.inventory_cmd)
        logger.error('Command failed: "%s", stderr follows', cmd_str)
        for line in err.stderr.decode().splitlines():
            logger.error(line)
        msg = f'Command failed: "{cmd_str}"'
        raise CommandExecutionError(msg) from None

    return _inventory_to_dict(
        data=result.stdout.decode(),
        transformations=agent.transformations,
        categories=categories,
    )


def available_categories() -> Iterable[str]:
    """
    List supported categories of inventory data
    """
    return CATEGORIES


if __name__ == '__main__':
    import json

    try:
        _ = __grains__
    except NameError:
        # Stub context
        __grains__ = {
            'kernel': 'Linux'
        }

    print(json.dumps(get(), indent=4))
