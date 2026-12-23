import shutil

import pytest

from relapse.shop.lab import Lab


def pytest_addoption(parser):
    parser.addoption("--shard", help="run part of the tests, such as 1/3")


def pytest_collection_modifyitems(config, items):
    if shard := config.getoption("--shard"):
        part, parts = map(int, shard.split("/"))
        items[:] = items[part - 1 :: parts]


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    """The seeded stock database, built once."""
    root = tmp_path_factory.mktemp("template")
    return Lab(root, traffic=False)._template_db()


@pytest.fixture(scope="session")
def shop(tmp_path_factory, template):
    root = tmp_path_factory.mktemp("shop")
    shutil.copyfile(template, root / template.name)
    lab = Lab(root, traffic=False)
    yield lab
    lab._halt()


class FakeLab:
    """Answers checks from a script. Keeps the workflow tests fast and exact."""

    def __init__(self, heals_with=None):
        self.heals_with, self.applied = heals_with, []

    def service_health(self):
        return {"storefront": "up", "orders": "up", "inventory": "up", "payments": "not responding"}

    def recent_changes(self):
        return {"changes": []}

    def service_logs(self, service):
        return {"problems": []}

    def apply(self, fix):
        self.applied.append((fix.action, fix.service, fix.key))
        return "done"

    def probe(self, n=12):
        ok = self.heals_with in self.applied
        return {"success_rate": 1.0 if ok else 0.0, "p95_ms": 100, "statuses": {"200" if ok else "502": n}, "healthy": ok}

