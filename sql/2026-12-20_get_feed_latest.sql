-- Fix get_feed to return latest N messages in ascending order
CREATE OR REPLACE FUNCTION public.get_feed(p_task_id uuid DEFAULT NULL::uuid, p_limit integer DEFAULT 200)
 RETURNS TABLE(id uuid, task_id uuid, sender_type text, sender_name text, body text, created_at timestamp with time zone)
 LANGUAGE sql
 STABLE
 SET search_path TO ''
AS $function$
  select sub.id, sub.task_id, sub.sender_type, sub.sender_name, sub.body, sub.created_at
  from (
    select
      m.id,
      m.task_id,
      m.sender_type,
      case
        when m.sender_type = 'representative' then '대표님'
        when m.sender_type = 'system' then '시스템'
        else coalesce(a.display_name, '에이전트')
      end as sender_name,
      m.body,
      m.created_at
    from public.messages as m
    left join public.agents as a
      on m.sender_type = 'agent' and a.id = m.sender_id
    where (p_task_id is null and m.task_id is null) or m.task_id = p_task_id
    order by m.created_at desc, m.id desc
    limit least(coalesce(p_limit, 200), 500)
  ) as sub
  order by sub.created_at asc, sub.id asc;
$function$;
