"""venom model:types: stubs that tell an editor a model's columns and relationships."""

import ast
import importlib
import sys
import textwrap

import pytest

from venomorm import Schema
from venomorm.stubs import writeModelStubs

NOVELIST = '''
from venomorm import HasMany, Model


class Novelist(Model):
    casts = {"active": "boolean", "rating": "decimal:2"}
    appends = ["displayName"]

    novels = HasMany("Novel")
    nickname: str

    def greeting(this, loud: bool = False) -> str:
        return "hi"
'''

NOVEL = '''
from __future__ import annotations

from venomorm import Model


class Novel(Model):
    casts = {"published": "boolean"}

    def novelist(this):
        from stubapp.Models.Novelist import Novelist
        return this.belongsTo(Novelist)

    def scopePublished(this, query):
        return query.where("published", True)
'''


@pytest.fixture
def stubApp(tmp_path):
    models = tmp_path / "stubapp" / "Models"
    models.mkdir(parents=True)
    (tmp_path / "stubapp" / "__init__.py").write_text("", encoding="utf-8")
    (models / "__init__.py").write_text(
        "from stubapp.Models.Novelist import Novelist\nfrom stubapp.Models.Novel import Novel\n", encoding="utf-8")
    (models / "Novelist.py").write_text(textwrap.dedent(NOVELIST), encoding="utf-8")
    (models / "Novel.py").write_text(textwrap.dedent(NOVEL), encoding="utf-8")
    (models / "helpers.py").write_text("def nothingHere():\n    return 1\n", encoding="utf-8")
    Schema.create("novelists", lambda table: (
        table.id(), table.string("name"), table.string("bio").nullable(), table.boolean("active"),
        table.decimal("rating", 8, 2), table.timestamps()))
    Schema.create("novels", lambda table: (
        table.id(), table.string("title"), table.foreignId("novelist_id"), table.boolean("published")))
    sys.path.insert(0, str(tmp_path))
    yield tmp_path
    sys.path.remove(str(tmp_path))
    for name in [name for name in sys.modules if name == "stubapp" or name.startswith("stubapp.")]:
        del sys.modules[name]


def generated(stubApp, path):
    written = writeModelStubs("stubapp.Models", stubApp / ".venom" / "types", dateType=("datetime", "datetime"))
    target = stubApp / ".venom" / "types" / path
    assert target in written
    text = target.read_text(encoding="utf-8")
    ast.parse(text)
    return text


def test_columns_are_typed_from_the_table_and_casts(stubApp):
    text = generated(stubApp, "stubapp/Models/Novelist.pyi")
    assert "    id: int\n" in text
    assert "    name: str\n" in text
    assert "    bio: str | None\n" in text
    assert "    active: bool\n" in text
    assert "    rating: Decimal\n" in text
    assert "    created_at: datetime | None\n" in text
    assert "from decimal import Decimal" in text


def test_relationships_read_as_the_related_model(stubApp):
    assert "    novels: RelatedCollection[Novel]\n" in generated(stubApp, "stubapp/Models/Novelist.pyi")
    assert "    novelist: Novelist\n" in generated(stubApp, "stubapp/Models/Novel.pyi")


def test_the_authors_annotations_and_methods_are_kept(stubApp):
    text = generated(stubApp, "stubapp/Models/Novelist.pyi")
    assert "    nickname: str\n" in text
    assert "    def greeting(this, loud: bool=False) -> str: ..." in text
    assert "    displayName: Any\n" not in text  # appended values reach __getattr__, below


def test_unknown_names_are_errors_but_counts_and_appends_are_not(stubApp):
    text = generated(stubApp, "stubapp/Models/Novelist.pyi")
    getattrLine = next(line for line in text.splitlines() if "def __getattr__" in line)
    assert '"novels_count"' in getattrLine and '"displayName"' in getattrLine and '"pivot"' in getattrLine
    assert "name: Literal[" in getattrLine


def test_finders_return_the_model(stubApp):
    text = generated(stubApp, "stubapp/Models/Novelist.pyi")
    assert "def find(cls, key: Any, *columns: Any) -> Novelist | None: ..." in text
    assert "def findOrFail(cls, key: Any, *columns: Any) -> Novelist: ..." in text
    assert "def all(cls, *columns: Any) -> Collection[Novelist]: ..." in text


def test_a_column_named_like_a_scope_keeps_both(stubApp):
    assert "    published: ColumnScope[bool]\n" in generated(stubApp, "stubapp/Models/Novel.pyi")


def test_packages_reexport_their_models_and_other_modules_get_no_stub(stubApp):
    text = generated(stubApp, "stubapp/Models/__init__.pyi")
    assert "from stubapp.Models.Novelist import Novelist as Novelist" in text
    assert (stubApp / ".venom" / "types" / "stubapp" / "__init__.pyi").is_file()
    assert not (stubApp / ".venom" / "types" / "stubapp" / "Models" / "helpers.pyi").exists()


def test_stubs_import_nothing_at_runtime_and_leave_the_app_alone(stubApp):
    before = (stubApp / "stubapp" / "Models" / "Novelist.py").read_text(encoding="utf-8")
    generated(stubApp, "stubapp/Models/Novelist.pyi")
    assert (stubApp / "stubapp" / "Models" / "Novelist.py").read_text(encoding="utf-8") == before
    assert importlib.import_module("stubapp.Models").Novelist.__name__ == "Novelist"


def test_columns_report_nullability():
    Schema.create("notes", lambda table: (table.id(), table.string("title"), table.text("body").nullable()))
    columns = {column["name"]: column for column in Schema.getColumns("notes")}
    assert columns["title"]["nullable"] is False
    assert columns["body"]["nullable"] is True
    assert columns["id"]["nullable"] is False
