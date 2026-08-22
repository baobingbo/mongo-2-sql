WITH cte_1 AS (SELECT STRFTIME('%Y-%m-%d', t.order_date) AS ymd FROM orders AS t) SELECT * FROM cte_1 AS t
