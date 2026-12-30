"""Analytics MCP -- one tool for every calculation over the HR data."""
from typing import Any, Optional

from app.greythr import analytics
from app.greythr.client import SyntheticHRClient

_client = SyntheticHRClient()


def register(mcp) -> None:
    @mcp.tool()
    async def analyze_hr_data(
        scope: dict, dataset: str, start_date: Optional[str] = None, end_date: Optional[str] = None,
        filters: Optional[list[dict]] = None, group_by: Optional[list[str]] = None,
        metrics: Optional[list[dict]] = None, having: Optional[list[dict]] = None, sort: Optional[dict] = None,
        limit: Optional[int] = None, fields: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Counts, sums, averages, rankings, percentages and probabilities.
        `scope` is the caller's already-authorized boundary: {"employee_no"},
        {"manager_no"}, or {"everyone": true}, optionally with "department"."""
        try:
            return await _client.run(lambda db: analytics.analyze(
                db, scope=scope, dataset=dataset, start_date=start_date, end_date=end_date, filters=filters,
                group_by=group_by, metrics=metrics, having=having, sort=sort, limit=limit, fields=fields))
        except analytics.InvalidRequest as exc:
            return {"category": "INVALID_REQUEST", "error": str(exc)}
