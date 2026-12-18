"""舒适阅读界面叠加层：默认启用温润清爽的桌面聊天排版与视觉层级，并在设置-界面中提供切回经典界面的开关。"""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("comfort_ui_source_anchor_changed:" + before.splitlines()[0])
    return source.replace(before, after, 1)


def patch_app_html(source):
    anchor = "\t\t\t\tif (!localStorage?.theme) {"
    snippet = (
        "\t\t\t\ttry {\n"
        "\t\t\t\t\tif (localStorage.getItem('pl-comfort-ui') !== 'false') {\n"
        "\t\t\t\t\t\tdocument.documentElement.classList.add('pl-comfort-ui');\n"
        "\t\t\t\t\t}\n"
        "\t\t\t\t} catch {}\n\n"
        + anchor
    )
    return once(source, anchor, snippet)


def patch_root_layout(source):
    source = once(
        source,
        "\timport '../app.css';\n",
        "\timport '../app.css';\n\timport '$lib/styles/comfort-ui.css';\n",
    )
    anchor = (
        "\t$: if (typeof document !== 'undefined') {\n"
        "\t\tdocument.documentElement.classList.toggle(\n"
        "\t\t\t'high-contrast',\n"
        "\t\t\t$settings?.highContrastMode ?? false\n"
        "\t\t);"
    )
    replacement = (
        anchor
        + "\n\n\t\tconst comfortUiEnabled = $settings?.plComfortUi ?? true;\n"
        + "\t\tdocument.documentElement.classList.toggle('pl-comfort-ui', comfortUiEnabled);\n"
        + "\t\ttry {\n"
        + "\t\t\tlocalStorage.setItem('pl-comfort-ui', comfortUiEnabled ? 'true' : 'false');\n"
        + "\t\t} catch {}"
    )
    return once(source, anchor, replacement)


def patch_interface_settings(source):
    source = once(
        source,
        "\tlet highContrastMode = false;\n",
        "\tlet highContrastMode = false;\n\tlet plComfortUi = true;\n",
    )
    source = once(
        source,
        "\t\thighContrastMode = currentSettings?.highContrastMode ?? false;\n",
        "\t\thighContrastMode = currentSettings?.highContrastMode ?? false;\n"
        "\t\tplComfortUi = currentSettings?.plComfortUi ?? true;\n",
    )
    anchor = "\t<div>\n\t\t<div class={settingRowClass}>\n\t\t\t<label\n\t\t\t\tid=\"accessibility-mode-label\""
    toggle_block = """\t<div>
\t\t<div class={settingRowClass}>
\t\t\t<label
\t\t\t\tid="pl-comfort-ui-label"
\t\t\t\tclass={settingLabelClass}
\t\t\t\tfor="pl-comfort-ui-label-control"
\t\t\t>
\t\t\t\t{($i18n?.language ?? '').toLowerCase().startsWith('zh')
\t\t\t\t\t? '舒适阅读界面'
\t\t\t\t\t: $i18n.t('Comfort Reading Interface')}
\t\t\t</label>

\t\t\t<div class={settingControlClass}>
\t\t\t\t<Switch
\t\t\t\t\tariaLabelledbyId="pl-comfort-ui-label"
\t\t\t\t\ttooltip={true}
\t\t\t\t\tbind:state={plComfortUi}
\t\t\t\t\tinherited={isDefaultSetting('plComfortUi')}
\t\t\t\t\ton:change={() => {
\t\t\t\t\t\tsaveSettings({ plComfortUi });
\t\t\t\t\t}}
\t\t\t\t/>
\t\t\t</div>
\t\t</div>
\t\t<p class={settingDescriptionClass}>
\t\t\t{($i18n?.language ?? '').toLowerCase().startsWith('zh')
\t\t\t\t? '启用柔和分区、清晰阅读排版与轻量输入框；关闭后将恢复经典的 Open WebUI 界面外观。'
\t\t\t\t: $i18n.t('Use calm surface separation, comfortable reading typography, and a cleaner composer. Turn off to restore the classic Open WebUI look.')}
\t\t</p>
\t</div>

"""
    return once(source, anchor, toggle_block + anchor)


PATCHERS = {
    "src/app.html": patch_app_html,
    "src/routes/+layout.svelte": patch_root_layout,
    "src/lib/components/common/InterfaceSettings.svelte": patch_interface_settings,
}

ADDED_FILES = {
    "src/lib/styles/comfort-ui.css": HERE / "comfort-ui.css",
}


def apply(root, check=False):
    """校验整套前后像后再写入隔离源码；不修改后端、依赖或旧叠加层。"""
    root = Path(root).resolve(strict=True)
    files = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["files"]
    expected_keys = set(PATCHERS.keys()) | set(ADDED_FILES.keys())
    if set(files.keys()) != expected_keys:
        raise ValueError("comfort_ui_file_inventory_changed")

    updates = {}
    for relative, transform in PATCHERS.items():
        target = root / relative
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError("comfort_ui_invalid_path:" + relative)
        source = target.read_bytes()
        if hashlib.sha256(source).hexdigest() != files[relative]["before_sha256"]:
            raise ValueError("comfort_ui_baseline_changed:" + relative)
        result = transform(source.decode("utf-8")).encode("utf-8")
        if hashlib.sha256(result).hexdigest() != files[relative]["after_sha256"]:
            raise ValueError("comfort_ui_result_changed:" + relative)
        updates[target] = result

    for relative, asset_path in ADDED_FILES.items():
        target = root / relative
        if target.exists():
            raise ValueError("comfort_ui_added_file_exists:" + relative)
        if not target.parent.resolve().is_relative_to(root) and target.parent.exists():
            raise ValueError("comfort_ui_invalid_path:" + relative)
        result = asset_path.read_bytes()
        if files[relative]["before_sha256"] is not None:
            raise ValueError("comfort_ui_added_before_not_null:" + relative)
        if hashlib.sha256(result).hexdigest() != files[relative]["after_sha256"]:
            raise ValueError("comfort_ui_result_changed:" + relative)
        updates[target] = result

    if not check:
        for target, result in updates.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    apply(args.root, args.check)
