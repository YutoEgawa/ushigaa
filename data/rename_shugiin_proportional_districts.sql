-- 衆議院の比例11ブロックの表示名を変更する。同じ状態での再実行は変更なし。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.districts IN SHARE ROW EXCLUSIVE MODE;

DO $$
DECLARE
    blocks CONSTANT text[] := ARRAY[
        '北海道', '東北', '北関東', '南関東', '東京', '北陸信越',
        '東海', '近畿', '中国', '四国', '九州'
    ];
    total integer;
    known integer;
    old_names integer;
    new_names integer;
BEGIN
    SELECT count(*),
           count(DISTINCT block_name) FILTER (WHERE block_name = ANY(blocks)),
           count(*) FILTER (WHERE name = block_name),
           count(*) FILTER (WHERE name = '比例（' || block_name || 'ブロック）')
      INTO total, known, old_names, new_names
      FROM public.districts
     WHERE house = 'shugiin' AND type = 'proportional';

    IF total <> 11 OR known <> 11 THEN
        RAISE EXCEPTION '衆議院比例の11ブロックに不足・重複・対象外の行があります';
    END IF;
    IF old_names <> 11 AND new_names <> 11 THEN
        RAISE EXCEPTION '想定外の名称、または旧名と新名の混在があります';
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.districts
         WHERE house = 'shugiin' AND type IS DISTINCT FROM 'proportional'
           AND name IN (SELECT '比例（' || block_name || 'ブロック）' FROM unnest(blocks) AS b(block_name))
    ) THEN
        RAISE EXCEPTION '変更先の名称が別の衆議院選挙区で使われています';
    END IF;

    UPDATE public.districts
       SET name = '比例（' || block_name || 'ブロック）'
     WHERE house = 'shugiin' AND type = 'proportional'
       AND name IS DISTINCT FROM '比例（' || block_name || 'ブロック）';

    IF (SELECT count(*) FROM public.districts
         WHERE house = 'shugiin' AND type = 'proportional'
           AND block_name = ANY(blocks) AND name = '比例（' || block_name || 'ブロック）') <> 11 THEN
        RAISE EXCEPTION '更新後の名称が11件揃っていません';
    END IF;
END;
$$;
COMMIT;
