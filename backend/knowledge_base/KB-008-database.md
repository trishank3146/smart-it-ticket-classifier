# KB-008: Database errors, slowness and restores
Category: Database

## Symptoms
Database slow, query timeout, deadlock error, cannot connect to the database, backup failed, data missing after a job, restore request, storage almost full, new database or read access needed.

## Resolution steps
1. Check the database server health dashboard for CPU, connections and storage.
2. For slow queries, capture the query and its execution plan; check for missing indexes.
3. For deadlocks, identify the competing transactions in the database error log.
4. Restores need approval from the data owner and are done from the latest good backup.
5. Production issues affecting orders or customers are Critical.

## Escalate to
Database Administration for restores, production incidents and access changes.
