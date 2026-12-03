-- Run on the hub with sqlite3 -readonly, bind :hub_name to the hub's configured display name,
-- then read this file with .read. This is a candidate list; the stored names will stay as they are.
-- A mismatch is evidence to review, not proof of the original lookup. The reports and placements
-- are snapshots, and session_team records the kind of project, not which machine supplied it.
WITH node_reports AS (
    SELECT CASE json_extract(report.value, '$.source')
               WHEN 'remote_control' THEN json_extract(report.value, '$.id')
               ELSE nodes.name || '~' || json_extract(report.value, '$.id')
           END AS session_id,
           nodes.name AS machine,
           'node report' AS evidence,
           json_extract(report.value, '$.on_host') AS reported_on_host,
           json_extract(report.value, '$.project') AS reported_project
    FROM nodes, json_each(nodes.sessions) AS report
    WHERE report.type = 'object'
), candidates AS (
    SELECT * FROM node_reports
    UNION ALL
    SELECT a.session_id, json_extract(a.session, '$.node'), 'archive',
           json_extract(a.session, '$.on_host'), NULL
    FROM archived_sessions AS a
    WHERE json_extract(a.session, '$.node') IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM node_reports AS n WHERE n.session_id = a.session_id)
    UNION ALL
    SELECT t.session_id, substr(t.session_id, 1, instr(t.session_id, '~') - 1), 'node id', NULL, NULL
    FROM session_team AS t
    WHERE instr(t.session_id, '~') > 0
      AND NOT EXISTS (SELECT 1 FROM node_reports AS n WHERE n.session_id = t.session_id)
      AND NOT EXISTS (
          SELECT 1 FROM archived_sessions AS a
          WHERE a.session_id = t.session_id AND json_extract(a.session, '$.node') IS NOT NULL
      )
    UNION ALL
    SELECT m.session_id, m.machine, 'manual placement', NULL, NULL
    FROM session_marks AS m
    WHERE m.machine <> :hub_name COLLATE NOCASE
      AND m.machine <> ''
      AND instr(m.session_id, '~') = 0
      AND NOT EXISTS (SELECT 1 FROM node_reports AS n WHERE n.session_id = m.session_id)
      AND NOT EXISTS (
          SELECT 1 FROM archived_sessions AS a
          WHERE a.session_id = m.session_id AND json_extract(a.session, '$.node') IS NOT NULL
      )
)
SELECT t.session_id, t.project AS stored_project, t.project_source, c.machine, c.evidence,
       c.reported_on_host, c.reported_project,
       t.project <> c.reported_project AS differs_from_report
FROM session_team AS t
JOIN candidates AS c USING (session_id)
WHERE t.project IS NOT NULL AND t.project_auto = 1
ORDER BY differs_from_report DESC, t.session_id, c.machine;
