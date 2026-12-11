"""Factory.useNamespace(), Factory.useModelNamespace() and the name-guessing hooks, as Laravel's
Factory::useNamespace() and guessFactoryNamesUsing(): factories and models found anywhere."""

import sys

import pytest

from venomorm.factories import Factory, resolveFactory


@pytest.fixture
def layout(tmp_path, monkeypatch):
    files = {
        "shop/__init__.py": "",
        "shop/data/__init__.py": "",
        "shop/data/factories/__init__.py": "",
        "shop/data/factories/WidgetFactory.py": (
            "from venomorm.factories import Factory\n\n\n"
            "class WidgetFactory(Factory):\n    def definition(this):\n        return {'name': 'gear'}\n"
        ),
        "shop/domain/__init__.py": "",
        "shop/domain/Widget.py": "class Widget:\n    pass\n",
    }
    for relativePath, content in files.items():
        file = tmp_path / relativePath
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    before = Factory.namespaces()
    yield tmp_path
    Factory.useNamespace(before["factories"])
    Factory.useModelNamespace(before["models"])
    Factory.guessFactoryNamesUsing(None)
    Factory.guessModelNamesUsing(None)
    for name in [module for module in sys.modules if module == "shop" or module.startswith("shop.")]:
        sys.modules.pop(name, None)


def test_defaults_are_laravels():
    assert Factory.namespaces() == {"factories": "database.factories", "models": "app.Models"}


def test_a_moved_factory_namespace_is_searched(layout):
    with pytest.raises(LookupError, match="database/factories/WidgetFactory.py"):
        resolveFactory("Widget")
    Factory.useNamespace("shop.data.factories")
    factory = resolveFactory("Widget")
    assert type(factory).__name__ == "WidgetFactory"
    Factory.useNamespace("shop.missing")
    with pytest.raises(LookupError, match="shop/missing/WidgetFactory.py"):
        resolveFactory("Widget")


def test_a_moved_model_namespace_names_the_model(layout):
    Factory.useNamespace("shop.data.factories")
    Factory.useModelNamespace("shop.domain")
    assert resolveFactory("Widget").modelName().__module__ == "shop.domain.Widget"


def test_guessers_win_over_namespaces(layout):
    Factory.guessFactoryNamesUsing(lambda modelName: f"shop.data.factories.{modelName}Factory.{modelName}Factory")
    factory = resolveFactory("Widget")
    assert type(factory).__name__ == "WidgetFactory"
    Factory.guessModelNamesUsing(lambda factory: "shop.domain.Widget.Widget")
    assert factory.modelName().__name__ == "Widget"


def test_models_in_one_module_are_found(layout):
    (layout / "shop/catalog.py").write_text("class Widget:\n    pass\n", encoding="utf-8")
    Factory.useNamespace("shop.data.factories")
    Factory.useModelNamespace("shop.catalog")
    assert resolveFactory("Widget").modelName().__module__ == "shop.catalog"
    Factory.useModelNamespace("shop")
    with pytest.raises(LookupError, match="useModelNamespace"):
        resolveFactory("Widget").modelName()
