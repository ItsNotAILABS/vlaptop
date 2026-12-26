"""Chart tests use the actual canonical Fleet with the opt-in extension."""
from vlaptop.fleet import Fleet as BaseFleet
from vlaptop.chart_extension import ChartWorkstation

class Fleet(BaseFleet):
    def __init__(self,root,admin,**kwargs):
        extension=ChartWorkstation(**kwargs)
        super().__init__(root,admin,chart_workstation=extension)
        self.catalog=extension.catalog
        self.charts=extension.charts
        self.books=extension.books
        self.market_budget=extension.market_budget
