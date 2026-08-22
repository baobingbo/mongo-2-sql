WITH cte_1 AS (SELECT DATE_FORMAT(t.order_date, '%Y-%m-%d') AS ymd FROM orders AS t) SELECT * FROM cte_1 AS t
