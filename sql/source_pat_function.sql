-- Run as the New API PostgreSQL table owner in the New API database.
-- Grant EXECUTE to the application's source reader role separately.
-- This is NOT a monitoring-database migration.
CREATE OR REPLACE FUNCTION public.statistics_ensure_user_pat(operator_id bigint, target_id bigint, candidate text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor_role integer; target_role integer; existing text; target_status integer;
BEGIN
 SELECT role INTO actor_role FROM public.users
 WHERE id=operator_id AND status=1 AND deleted_at IS NULL;
 IF actor_role IS NULL OR actor_role<10 THEN RAISE EXCEPTION 'invalid operator'; END IF;
 SELECT role,status,access_token INTO target_role,target_status,existing FROM public.users
 WHERE id=target_id AND deleted_at IS NULL FOR UPDATE;
 IF target_role IS NULL OR target_status<>1 THEN RAISE EXCEPTION 'unavailable target'; END IF;
 IF actor_role<>100 AND actor_role<=target_role AND operator_id<>target_id THEN
  RAISE EXCEPTION 'insufficient permission';
 END IF;
 IF existing IS NOT NULL AND existing<>'' THEN RETURN existing; END IF;
 IF candidate IS NULL OR length(candidate) NOT IN (28,32) OR candidate !~ '^[A-Za-z0-9+/]+={0,2}$' THEN
  RAISE EXCEPTION 'invalid candidate';
 END IF;
 IF EXISTS(SELECT 1 FROM public.users WHERE access_token=candidate) THEN
  RAISE unique_violation USING MESSAGE='PAT collision';
 END IF;
 IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='users' AND column_name='access_token_created_at') THEN
  EXECUTE 'UPDATE public.users SET access_token=$1, access_token_created_at=extract(epoch from clock_timestamp())::bigint WHERE id=$2 AND (access_token IS NULL OR access_token='''')' USING candidate,target_id;
 ELSE
  UPDATE public.users SET access_token=candidate WHERE id=target_id AND (access_token IS NULL OR access_token='');
 END IF;
 SELECT access_token INTO existing FROM public.users WHERE id=target_id;
 RETURN existing;
END $$;
REVOKE ALL ON FUNCTION public.statistics_ensure_user_pat(bigint,bigint,text) FROM PUBLIC;
-- Example (replace with your existing reader role):
-- GRANT EXECUTE ON FUNCTION public.statistics_ensure_user_pat(bigint,bigint,text) TO cockpit_reader;

-- New-style PATs are generated and encrypted by Cockpit. This source-side
-- receipt contains no plaintext and survives token/user deletion so a retry
-- cannot resurrect a token the owner revoked. Never add a cascading FK here.
CREATE TABLE IF NOT EXISTS public.cockpit_pat_issuances (
 source_instance_id uuid NOT NULL,
 user_id bigint NOT NULL CHECK (user_id > 0),
 generation_id uuid NOT NULL,
 token_hash varchar(64) NOT NULL CHECK (token_hash ~ '^[0-9a-f]{64}$'),
 token_hint varchar(4) NOT NULL CHECK (token_hint ~ '^[A-Za-z0-9]{4}$'),
 upstream_token_id bigint NOT NULL,
 created_at bigint NOT NULL,
 PRIMARY KEY (source_instance_id,user_id),
 UNIQUE (source_instance_id,generation_id),
 UNIQUE (token_hash)
);
-- Existing receipts describe the original ten-scope issuance. Persist the
-- issued profile separately from the live PAT, so a deliberate scope removal
-- is never mistaken for an old managed PAT that still needs upgrading.
ALTER TABLE public.cockpit_pat_issuances
 ADD COLUMN IF NOT EXISTS issued_scopes jsonb NOT NULL DEFAULT
 '["account_security:read","account_security:write","api_key:read","api_key:reveal","api_key:write","profile:read","profile:write","usage:read","wallet:read","wallet:write"]'::jsonb;
REVOKE ALL ON TABLE public.cockpit_pat_issuances FROM PUBLIC;

-- The application reader receives EXECUTE only; it cannot insert arbitrary
-- scopes, change someone else's PAT, read plaintext, or delete the receipt.
CREATE OR REPLACE FUNCTION public.statistics_ensure_user_pat_v2(
 p_operator_id bigint, p_target_id bigint, p_source_instance_id uuid,
 p_generation_id uuid, p_token_hash text, p_token_hint text
)
RETURNS TABLE(upstream_token_id bigint, issuance_state text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
 v_actor_role integer;
 v_target_role integer;
 v_target_status integer;
 v_receipt public.cockpit_pat_issuances%ROWTYPE;
 v_grant record;
 v_token_id bigint;
 v_now bigint;
 v_personal_scopes constant jsonb := '["account_security:read","account_security:write","api_key:read","api_key:reveal","api_key:write","profile:read","profile:write","usage:read","wallet:read","wallet:write"]'::jsonb;
 v_admin_scopes constant jsonb := '["account_security:read","account_security:write","api_key:read","api_key:reveal","api_key:write","profile:read","profile:write","usage:read","user:read","user:write","wallet:read","wallet:write"]'::jsonb;
 v_scopes jsonb;
BEGIN
 IF p_operator_id IS NULL OR p_operator_id <= 0 OR p_target_id IS NULL OR p_target_id <= 0
    OR p_source_instance_id IS NULL OR p_generation_id IS NULL
    OR p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$'
    OR p_token_hint IS NULL OR p_token_hint !~ '^[A-Za-z0-9]{4}$' THEN
  RAISE EXCEPTION 'invalid PAT issuance metadata';
 END IF;
 IF to_regclass('public.user_access_tokens') IS NULL THEN
  RAISE EXCEPTION 'scoped PAT schema unavailable';
 END IF;
 -- Consistent user-lock ordering protects authorization and serializes this
 -- issuance with official New API creation, which also locks the owner's row.
 PERFORM u.id FROM public.users AS u
 WHERE u.id IN (p_operator_id,p_target_id) ORDER BY u.id FOR UPDATE;
 SELECT u.role INTO v_actor_role FROM public.users AS u
 WHERE u.id=p_operator_id AND u.status=1 AND u.deleted_at IS NULL;
 IF v_actor_role IS NULL OR v_actor_role<10 THEN
  RAISE EXCEPTION 'invalid operator';
 END IF;
 SELECT u.role,u.status INTO v_target_role,v_target_status FROM public.users AS u
 WHERE u.id=p_target_id AND u.deleted_at IS NULL;
 IF v_target_role IS NULL OR v_target_status IS DISTINCT FROM 1 THEN
  RAISE EXCEPTION 'unavailable target';
 END IF;
 IF v_actor_role<>100 AND v_actor_role<=v_target_role AND p_operator_id<>p_target_id THEN
  RAISE EXCEPTION 'insufficient permission';
 END IF;
 -- One policy for the selected owner, not for the requested feature or actor.
 -- Administrative owners receive only Cockpit's user-management scopes in
 -- addition to the complete personal profile, never unrelated admin/system
 -- scopes. No scope list is accepted from the reader as an issuance argument.
 v_scopes := CASE WHEN v_target_role>=10 THEN v_admin_scopes ELSE v_personal_scopes END;
 SELECT r.* INTO v_receipt FROM public.cockpit_pat_issuances AS r
 WHERE r.source_instance_id=p_source_instance_id AND r.user_id=p_target_id;
 IF FOUND THEN
  IF v_receipt.generation_id<>p_generation_id OR v_receipt.token_hash<>p_token_hash
     OR v_receipt.token_hint<>p_token_hint THEN
   RETURN QUERY SELECT v_receipt.upstream_token_id,'changed'::text;
   RETURN;
  END IF;
  SELECT p.id::bigint,p.user_id,p.token_hash,p.token_hint,p.scopes,p.expires_at
  INTO v_grant FROM public.user_access_tokens AS p
  WHERE p.id=v_receipt.upstream_token_id FOR UPDATE;
  IF NOT FOUND THEN
   RETURN QUERY SELECT v_receipt.upstream_token_id,'revoked'::text;
   RETURN;
  END IF;
  IF v_grant.user_id IS DISTINCT FROM p_target_id OR v_grant.token_hash IS DISTINCT FROM p_token_hash
     OR v_grant.token_hint IS DISTINCT FROM p_token_hint OR v_grant.expires_at IS DISTINCT FROM 0
     OR v_grant.scopes IS NULL OR v_grant.scopes::jsonb<>v_receipt.issued_scopes THEN
   RETURN QUERY SELECT v_receipt.upstream_token_id,'changed'::text;
   RETURN;
  END IF;
  IF v_receipt.issued_scopes<>v_scopes THEN
   -- Upgrade only a still-intact, receipt-bound old personal profile for a
   -- currently administrative owner. Advance both records atomically while
   -- retaining the exact token/generation. A later scope removal mismatches
   -- the advanced receipt above and is not silently repaired. Demotion does
   -- not rewrite or downgrade an administrative grant either.
   IF v_receipt.issued_scopes=v_personal_scopes AND v_scopes=v_admin_scopes THEN
    UPDATE public.user_access_tokens AS p SET scopes=v_scopes::text
    WHERE p.id=v_receipt.upstream_token_id;
    UPDATE public.cockpit_pat_issuances AS r SET issued_scopes=v_scopes
    WHERE r.source_instance_id=p_source_instance_id AND r.user_id=p_target_id;
   ELSE
    RETURN QUERY SELECT v_receipt.upstream_token_id,'changed'::text;
    RETURN;
   END IF;
  END IF;
  RETURN QUERY SELECT v_receipt.upstream_token_id,'existing'::text;
  RETURN;
 END IF;
 IF (SELECT count(*) FROM public.user_access_tokens AS p WHERE p.user_id=p_target_id)>=20 THEN
  RAISE EXCEPTION 'PAT limit reached';
 END IF;
 v_now := extract(epoch FROM clock_timestamp())::bigint;
 INSERT INTO public.user_access_tokens(
  user_id,name,token_hash,token_hint,scopes,expires_at,last_used_at,last_used_ip,created_at
 ) VALUES (
  p_target_id,'Cockpit managed PAT',p_token_hash,p_token_hint,v_scopes::text,0,0,'',v_now
 ) RETURNING id INTO v_token_id;
 INSERT INTO public.cockpit_pat_issuances(
  source_instance_id,user_id,generation_id,token_hash,token_hint,upstream_token_id,created_at,issued_scopes
 ) VALUES (
  p_source_instance_id,p_target_id,p_generation_id,p_token_hash,p_token_hint,v_token_id,v_now,v_scopes
 );
 RETURN QUERY SELECT v_token_id,'created'::text;
END $$;
REVOKE ALL ON FUNCTION public.statistics_ensure_user_pat_v2(bigint,bigint,uuid,uuid,text,text) FROM PUBLIC;
-- GRANT EXECUTE ON FUNCTION public.statistics_ensure_user_pat_v2(bigint,bigint,uuid,uuid,text,text) TO cockpit_reader;
