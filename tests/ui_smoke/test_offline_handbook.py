"""Searchable guide and direct task navigation."""

from unittest.mock import Mock

from mathagent.app.i18n import handbook
from mathagent.app.views.library import Library
from mathagent.core.book import family
from mathagent.services.model_script import EXAMPLES


def test_guide_search(qtbot):
    owner = Mock()
    page = Library(owner, True)
    qtbot.addWidget(page)
    page.show()
    assert page.go.text() == "打开降温示例"
    page.search.setText("pid 超调")
    assert page.go.text() == "打开 PID 示例"
    assert "本机试调 PID" in page.text.toPlainText()
    page.search.setText("没有这样的内容")
    assert page.text.toPlainText() == handbook.NO_MATCH
    assert page.go.isHidden()
    page.apply()
    owner._switch_pane.assert_not_called()
    page.search.clear()
    page.search.setText("导入与清洗")
    page.go.click()
    owner._switch_pane.assert_called_once_with("import")


def test_task_destinations(qtbot):
    assert {t.example for t in handbook.LESSONS} == {family(s) for s in EXAMPLES.values()}
    owner = Mock()
    for guide in (True, False):
        page = Library(owner, guide)
        qtbot.addWidget(page)
        for i, topic in enumerate(page.topics):
            assert bool(topic.pane) != bool(topic.example)
            page.listing.setCurrentRow(i)
            assert topic.title in page.text.toPlainText()
            assert page.go.text() == topic.action
            page.go.click()
            owner._switch_pane.assert_called_with(topic.pane or "studio")
            if topic.example:
                assert family(owner._studio.load.call_args.args[0]) == topic.example
