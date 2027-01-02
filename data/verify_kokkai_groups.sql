-- One call only. Start with one bucket, increase to at most four after timing.
begin;
set local statement_timeout = '5s';
set local lock_timeout = '2s';
select kokkai_frozen.verify_range(0,1);
commit;
