# Incremental HTTP delivery

With the workspace packages installed, run python benchmarks/measure_h2.py and python benchmarks/measure_h3.py. The first checks whether the handler emits the first of eight 4 KiB chunks before the producer finishes. The second checks incremental HTTP/3 DATA parsing with 1 KiB fragments. Neither measures network latency.

An ordinary multi-message response now delivers data as the application produces it. Provide representation metadata up front when known. Applications requiring automatic whole-entity processing such as computed ETags and length can set the advertised extension field "tigr.http.response.buffer" to True on http.response.start. This retains the response collector and its spool threshold. Declared trailer responses also retain collection. Single-message responses keep the existing entity pipeline.

See the paired Tigrbl PR https://github.com/tigrbl/tigrbl/pull/157 for baseline and per-stage results.
