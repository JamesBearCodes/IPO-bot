-- NSEP Bot Problems Readable SQL Dump
-- Generated at: 2026-11-27 16:11:55
-- You can inspect or execute these statements in any SQLite/SQL viewer.

BEGIN TRANSACTION;

INSERT OR REPLACE INTO problems (id, latex_text, answer_latex, subject, difficulty, use_count, solve_count, created_by, created_at, problem_type, official_solution, correct_option, numeric_answer, numeric_tolerance, numeric_unit, optical_image_enabled, image_url, solution_image_url, source, source_problem) VALUES (1, 'b;ah', 'bbbbb', 'mechanics', 6, 4, 0, '1488148318247718923', '2026-11-27 16:06:58', 'subjective', 'bbbbbghdfidfiaf', NULL, NULL, NULL, NULL, 1, 'assets/diagrams/problem_1_457bebde79.png', 'assets/diagrams/solution_1_ef81da57d0.png', 'Irodov', '4.12');
INSERT OR REPLACE INTO problem_hints (problem_id, hint_number, hint_text) VALUES (1, 1, '677');

COMMIT;
