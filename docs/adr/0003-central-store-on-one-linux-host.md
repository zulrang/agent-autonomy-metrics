---
status: accepted
---
# Central store on one Linux host

Collected data from all machines is gathered on a single Linux machine, the central host, which holds the merged store used for analysis. Other machines only collect and deliver; they do not query or aggregate across hosts.

The storage format on the collectors and on the central host is a separate, open decision.
