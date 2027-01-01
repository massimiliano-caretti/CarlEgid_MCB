# metricsdb

A tiny in-memory time series store with a query client, used by the ops dashboard and the alerting job.

```python
from metricsdb import Client, MemoryBackend
client = Client(MemoryBackend({"cpu": [(0, 10.0), (30, 20.0)]}))
client.fetch_series("cpu", 0, 600, 60)     # [(0, 15.0)]
```
