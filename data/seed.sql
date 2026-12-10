-- M541 样本数据：3 门课 / 5 条作业 / 4 条待办
-- 日期以「运行当天」为基准相对生成，保证任何一天初始化都能演示「本周/下周/已过期」三种情况。
-- created_at 统一写本地时间字符串，便于人工核对。

INSERT INTO assignments (course, title, kind, due_at, due_date, est_minutes, user_id, created_at) VALUES
 ('高等数学', '习题册 3.1-3.4', 'homework',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+3 day')), date('now','localtime','+3 day'), 90, 'local', datetime('now','localtime')),
 ('大学英语', 'Unit 5 Essay', 'homework',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+5 day')), date('now','localtime','+5 day'), 60, 'local', datetime('now','localtime')),
 ('数据结构', '实验四：平衡树', 'project',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+7 day')), date('now','localtime','+7 day'), 150, 'local', datetime('now','localtime')),
 ('计算机网络', '第三章习题', 'homework',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+2 day')), date('now','localtime','+2 day'), NULL, 'local', datetime('now','localtime')),
 ('高等数学', '期中模拟卷', 'exam',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','-2 day')), date('now','localtime','-2 day'), 120, 'local', datetime('now','localtime'));

INSERT INTO tasks (title, course, due_at, due_date, priority, status, source, plan_id, dedup_key, user_id, created_at, updated_at) VALUES
 ('习题册 3.1-3.4', '高等数学',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+3 day')), date('now','localtime','+3 day'),
  'high', 'todo', 'user', NULL, 'seed:1', 'local', datetime('now','localtime'), datetime('now','localtime')),
 ('背单词 Unit 4', '大学英语',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+1 day')), date('now','localtime','+1 day'),
  'low', 'done', 'user', NULL, 'seed:2', 'local', datetime('now','localtime'), datetime('now','localtime')),
 ('数据结构实验三', '数据结构',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+6 day')), date('now','localtime','+6 day'),
  'medium', 'doing', 'user', NULL, 'seed:3', 'local', datetime('now','localtime'), datetime('now','localtime')),
 ('整理计网笔记', '计算机网络',
  strftime('%Y-%m-%dT23:59:00+08:00', date('now','localtime','+4 day')), date('now','localtime','+4 day'),
  'medium', 'todo', 'user', NULL, 'seed:4', 'local', datetime('now','localtime'), datetime('now','localtime'));
