WITH cte_1 AS (SELECT TO_CHAR(t.order_date, 'YYYY-MM-DD') AS ymd FROM orders AS t) SELECT * FROM cte_1 AS t
