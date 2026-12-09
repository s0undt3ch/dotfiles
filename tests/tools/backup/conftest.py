import pytest
from toolr.testing import make_context, set_current_context


@pytest.fixture(autouse=True)
def toolr_context(tmp_path_factory):
    """Helpers reach `ctx.run` through the current context."""
    with set_current_context(make_context(tmp_path_factory.mktemp("repo"))):
        yield
