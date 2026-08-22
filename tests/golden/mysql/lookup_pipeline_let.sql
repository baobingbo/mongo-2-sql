WITH cte_1 AS (SELECT * FROM orders AS t), cte_2 AS (SELECT t._id AS _id, t.name AS name FROM users AS t LEFT JOIN cte_1 AS orders ON t._id = orders.cid) SELECT * FROM cte_2 AS t
