WITH cte_1 AS (SELECT t._id AS _id, t.name AS name FROM users AS t LEFT JOIN orders AS orders ON t._id = orders.cid) SELECT * FROM cte_1 AS t
