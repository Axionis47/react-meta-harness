"""AppWorld's application boundary around the shared tool catalog."""

from kernel.catalog import ToolCatalog


class Catalog(ToolCatalog):
    def __init__(self, tools, application):
        self.allowed_apps = {application, "supervisor", "api_docs"}
        super().__init__(t for t in tools if t["name"].split("__", 1)[0] in self.allowed_apps)
