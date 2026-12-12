--
-- PostgreSQL database dump
--

\restrict LDUTi2G0ih5drfwFdeLhUDWNuRHQZ2KlXO94CEEZZmRO2D1c5eob6hYiossbIij

-- Dumped from database version 17.6
-- Dumped by pg_dump version 17.10 (Homebrew)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: public; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA public;


--
-- Name: can_teach(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.can_teach() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.profiles
        WHERE id = (SELECT auth.uid()) AND role IN ('teacher', 'director', 'admin')
          AND deactivated_at IS NULL
    );
$$;


--
-- Name: content_versions_set_updated_at(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.content_versions_set_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;


--
-- Name: courses_touch_updated_at(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.courses_touch_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $$
BEGIN
  IF (to_jsonb(NEW) - 'translations_checked_at' - 'updated_at')
     IS NOT DISTINCT FROM (to_jsonb(OLD) - 'translations_checked_at' - 'updated_at') THEN
    NEW.updated_at = OLD.updated_at;
  ELSE
    NEW.updated_at = now();
  END IF;
  RETURN NEW;
END;
$$;


--
-- Name: custom_access_token_hook(jsonb); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.custom_access_token_hook(event jsonb) RETURNS jsonb
    LANGUAGE plpgsql STABLE
    SET search_path TO 'pg_catalog', 'public'
    AS $$ DECLARE claims jsonb; user_role text; BEGIN SELECT role INTO user_role FROM public.profiles WHERE id = (event->>'user_id')::uuid; claims := event->'claims'; claims := jsonb_set(claims, '{user_role}', to_jsonb(COALESCE(user_role, 'student'))); event := jsonb_set(event, '{claims}', claims); RETURN event; END; $$;


--
-- Name: dc_schedule_assert_publishable(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.dc_schedule_assert_publishable() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $$
DECLARE q_status TEXT; q_rejected BOOLEAN; q_pub TIMESTAMPTZ;
BEGIN
    SELECT status, rejected, published_at INTO q_status, q_rejected, q_pub
      FROM daily_challenge_questions WHERE id = NEW.question_id;
    IF q_status IS DISTINCT FROM 'published' THEN
        RAISE EXCEPTION 'daily_challenge_schedule.question_id % is not at status=published (current: %)', NEW.question_id, q_status USING ERRCODE = 'check_violation';
    END IF;
    IF q_rejected THEN
        RAISE EXCEPTION 'daily_challenge_schedule.question_id % is rejected; cannot schedule', NEW.question_id USING ERRCODE = 'check_violation';
    END IF;
    IF q_pub IS NULL THEN
        RAISE EXCEPTION 'daily_challenge_schedule.question_id % has NULL published_at', NEW.question_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;


--
-- Name: fulfil_invitations_after_change(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fulfil_invitations_after_change() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
DECLARE
  person uuid;
BEGIN
  IF TG_TABLE_NAME = 'enrollments' THEN
    PERFORM public.fulfil_pending_invitations(NEW.user_id);
  ELSIF TG_TABLE_NAME = 'organization_members' THEN
    PERFORM public.fulfil_pending_invitations(NEW.user_id);
  ELSIF TG_TABLE_NAME = 'profiles' THEN
    PERFORM public.fulfil_pending_invitations(NEW.id);
  ELSIF TG_TABLE_NAME = 'invitations' THEN
    -- An invitation written for somebody who is already there.
    FOR person IN
      SELECT p.id FROM public.profiles AS p WHERE lower(p.email) = lower(NEW.email)
    LOOP
      PERFORM public.fulfil_pending_invitations(person);
    END LOOP;
  END IF;
  RETURN NULL;
END;
$$;


--
-- Name: anonymise_legal_acceptances(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.anonymise_legal_acceptances() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
BEGIN
  UPDATE public.legal_acceptances
     SET subject_hash = COALESCE(
           subject_hash,
           encode(sha256(convert_to(OLD.id::text, 'UTF8')), 'hex')
         ),
         user_id = NULL,
         ip = NULL
   WHERE user_id = OLD.id;
  RETURN OLD;
END;
$$;


--
-- Name: FUNCTION anonymise_legal_acceptances(); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.anonymise_legal_acceptances() IS 'Keeps the proof that somebody consented while removing who they were. See 20260917234500.';


--
-- Name: fulfil_pending_invitations(uuid); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.fulfil_pending_invitations(p_profile_id uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
DECLARE
  closed integer;
BEGIN
  -- p_profile_id NULL means every profile: the backfill.
  UPDATE public.invitations AS i
  SET status = 'fulfilled',
      fulfilled_at = now()
  FROM public.profiles AS p
  WHERE i.status = 'pending'
    AND (p_profile_id IS NULL OR p.id = p_profile_id)
    AND lower(p.email) = lower(i.email)
    AND CASE i.scope
          WHEN 'platform' THEN true
          WHEN 'organization' THEN EXISTS (
            SELECT 1 FROM public.organization_members AS m
            WHERE m.user_id = p.id
              AND m.organization_id = i.organization_id
              AND m.status = 'active'
              AND (CASE m.role WHEN 'student' THEN 0 WHEN 'teacher' THEN 1 WHEN 'director' THEN 2 ELSE -1 END)
                  >= (CASE i.role WHEN 'student' THEN 0 WHEN 'teacher' THEN 1 WHEN 'director' THEN 2 ELSE 4 END)
          )
          WHEN 'course' THEN EXISTS (
            SELECT 1 FROM public.enrollments AS e
            WHERE e.user_id = p.id AND e.course_id = i.course_id
          ) AND (
            i.role = 'student'
            OR EXISTS (
              SELECT 1 FROM public.organization_members AS m
              WHERE m.user_id = p.id
                AND m.organization_id = i.organization_id
                AND m.status = 'active'
                AND (CASE m.role WHEN 'student' THEN 0 WHEN 'teacher' THEN 1 WHEN 'director' THEN 2 ELSE -1 END)
                    >= (CASE i.role WHEN 'student' THEN 0 WHEN 'teacher' THEN 1 WHEN 'director' THEN 2 ELSE 4 END)
            )
          )
          ELSE false
        END;
  GET DIAGNOSTICS closed = ROW_COUNT;
  RETURN closed;
END;
$$;


--
-- Name: handle_new_user(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.handle_new_user() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
DECLARE
  claimed_role text := NEW.raw_user_meta_data->>'role';
  claimed_locale text := NEW.raw_user_meta_data->>'preferred_locale';
  safe_role text;
  has_locale boolean;
BEGIN
  safe_role := CASE
    WHEN claimed_role = 'student' THEN 'student'
    ELSE 'student'
  END;

  has_locale := claimed_locale IN ('ru', 'en', 'de', 'uk');

  INSERT INTO public.profiles (id, email, full_name, role, preferred_locale, locale_source)
  VALUES (
    NEW.id,
    NEW.email,
    COALESCE(NEW.raw_user_meta_data->>'full_name', NEW.raw_user_meta_data->>'name', ''),
    safe_role,
    -- The signup said nothing about language, so neither do we: 'en' here
    -- means "we had to write something down", and the 'default' below is
    -- what says so out loud. The client replaces both the moment it sees
    -- the reader's actual browser language.
    CASE WHEN has_locale THEN claimed_locale ELSE 'en' END,
    CASE WHEN has_locale THEN 'chosen' ELSE 'default' END
  )
  ON CONFLICT (id) DO UPDATE
  SET
    email = EXCLUDED.email,
    full_name = CASE
      WHEN EXCLUDED.full_name <> ''
        THEN EXCLUDED.full_name
      ELSE public.profiles.full_name
    END;
  RETURN NEW;
END;
$$;


--
-- Name: is_director_of(uuid); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.is_director_of(org uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT org IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.organization_members m
        JOIN public.profiles p ON p.id = m.user_id AND p.deactivated_at IS NULL
        WHERE m.user_id = (SELECT auth.uid()) AND m.organization_id = org AND m.status = 'active'
          AND m.role = 'director'
    );
$$;


--
-- Name: FUNCTION is_director_of(org uuid); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.is_director_of(org uuid) IS 'Active director of this organization, with an open account. false for NULL. Platform admin is not a membership role: policies say is_platform_staff() OR is_director_of().';


--
-- Name: is_member_of(uuid); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.is_member_of(org uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT org IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.organization_members m
        JOIN public.profiles p ON p.id = m.user_id AND p.deactivated_at IS NULL
        WHERE m.user_id = (SELECT auth.uid()) AND m.organization_id = org AND m.status = 'active'
    );
$$;


--
-- Name: FUNCTION is_member_of(org uuid); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.is_member_of(org uuid) IS 'Active member of this organization in any role, with an open account. false for NULL — a NULL organization must never satisfy a comparison.';


--
-- Name: is_open_account(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.is_open_account() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.profiles
        WHERE id = (SELECT auth.uid()) AND deactivated_at IS NULL
    );
$$;


--
-- Name: FUNCTION is_open_account(); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.is_open_account() IS 'The signed-in account is open (profiles.deactivated_at IS NULL); says nothing about a role. For policies that admit a person by a row they hold -- an enrollment, their own folder -- rather than by a role. See 20261023230000.';


--
-- Name: is_platform_staff(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.is_platform_staff() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.profiles
        WHERE id = (SELECT auth.uid()) AND role = 'admin'
          AND deactivated_at IS NULL
    );
$$;


--
-- Name: is_staff_of(uuid); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.is_staff_of(org uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT org IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.organization_members m
        JOIN public.profiles p ON p.id = m.user_id AND p.deactivated_at IS NULL
        WHERE m.user_id = (SELECT auth.uid()) AND m.organization_id = org AND m.status = 'active'
          AND m.role IN ('teacher', 'director')
    );
$$;


--
-- Name: FUNCTION is_staff_of(org uuid); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.is_staff_of(org uuid) IS 'Active teacher or director of this organization, with an open account. false for NULL.';


--
-- Name: member_organization_ids(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.member_organization_ids() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
    SELECT m.organization_id FROM public.organization_members m
    JOIN public.profiles p ON p.id = m.user_id AND p.deactivated_at IS NULL
    WHERE m.user_id = (SELECT auth.uid()) AND m.status = 'active';
$$;


--
-- Name: FUNCTION member_organization_ids(); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.member_organization_ids() IS 'Every organization the signed-in account is an active member of, in any role.';


--
-- Name: mirror_profile_role(uuid); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.mirror_profile_role(p_user uuid) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
DECLARE
  mirrored text;
BEGIN
  SELECT m.role INTO mirrored
  FROM public.organization_members AS m
  WHERE m.user_id = p_user AND m.status = 'active'
  ORDER BY CASE m.role WHEN 'director' THEN 2 WHEN 'teacher' THEN 1 ELSE 0 END DESC
  LIMIT 1;
  mirrored := COALESCE(mirrored, 'student');
  UPDATE public.profiles
     SET role = mirrored
   WHERE id = p_user AND role <> 'admin' AND role <> mirrored;
END;
$$;


--
-- Name: FUNCTION mirror_profile_role(p_user uuid); Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON FUNCTION public.mirror_profile_role(p_user uuid) IS 'profiles.role := highest active organization_members.role (director > teacher > student), student with none; admin is never touched. See 20261003165050.';


--
-- Name: organization_members_mirror_profile_role(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.organization_members_mirror_profile_role() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'pg_temp'
    AS $$
BEGIN
  IF TG_OP IN ('INSERT', 'UPDATE') THEN
    PERFORM public.mirror_profile_role(NEW.user_id);
  END IF;
  -- A row that moved to another person, or went away, changes the old
  -- person's answer too.
  IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.user_id IS DISTINCT FROM NEW.user_id) THEN
    PERFORM public.mirror_profile_role(OLD.user_id);
  END IF;
  RETURN NULL;
END;
$$;


--
-- Name: profiles_protect_immutable_fields(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.profiles_protect_immutable_fields() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $_$
BEGIN
  -- Only enforce for client-side writes. FastAPI connects as
  -- ``postgres`` and the service_role JWT becomes ``service_role`` --
  -- both bypass this guard so legitimate server mutations keep working.
  IF current_user <> 'authenticated' THEN
    RETURN NEW;
  END IF;
  IF OLD.deactivated_at IS NOT NULL THEN
    RAISE EXCEPTION 'a deactivated account cannot be edited'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.id IS DISTINCT FROM OLD.id THEN
    RAISE EXCEPTION 'profiles.id is immutable from client writes'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.role IS DISTINCT FROM OLD.role THEN
    RAISE EXCEPTION 'profiles.role can only be changed by an administrator'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.email IS DISTINCT FROM OLD.email THEN
    RAISE EXCEPTION 'profiles.email is mirrored from auth.users and cannot be changed directly'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'profiles.created_at is immutable'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN
    RAISE EXCEPTION 'profiles.organization_id is granted by an invitation or a director, not by the client'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.deactivated_at IS DISTINCT FROM OLD.deactivated_at THEN
    RAISE EXCEPTION 'profiles.deactivated_at can only be changed by an administrator'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
    RAISE EXCEPTION 'profiles.deleted_at is recorded by the server'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.onboarding_completed_at IS DISTINCT FROM OLD.onboarding_completed_at THEN
    RAISE EXCEPTION 'profiles.onboarding_completed_at is recorded by the server'
      USING ERRCODE = 'check_violation';
  END IF;
  -- Reserved until a number can be verified: an unverified phone written
  -- from the browser would later look like a confirmed one.
  IF NEW.phone IS DISTINCT FROM OLD.phone THEN
    RAISE EXCEPTION 'profiles.phone cannot be set until phone verification exists'
      USING ERRCODE = 'check_violation';
  END IF;
  -- The iCal rotation floor: lowered, it revives every switched-off link.
  IF NEW.calendar_ical_min_iat IS DISTINCT FROM OLD.calendar_ical_min_iat THEN
    RAISE EXCEPTION 'profiles.calendar_ical_min_iat is recorded by the server'
      USING ERRCODE = 'check_violation';
  END IF;
  -- A photo is the person's own upload, or none. The frontend stores the
  -- same-origin proxy path (`/img/avatars/<id>/<file>`, storage.ts
  -- getPublicUrl); the full Storage URL is the older shape. One file name,
  -- no further slash, no leading dot, no percent-escape or backslash: no
  -- way out of the folder.
  IF NEW.avatar_url IS DISTINCT FROM OLD.avatar_url
     AND NEW.avatar_url IS NOT NULL
     AND NEW.avatar_url !~ ('^/img/avatars/' || NEW.id::text || '/[^/?#%\\.][^/?#%\\]*$')
     AND NEW.avatar_url !~ ('^https?://[^/?#]+/storage/v1/object/public/avatars/'
                            || NEW.id::text || '/[^/?#%\\.][^/?#%\\]*$') THEN
    RAISE EXCEPTION 'profiles.avatar_url must be an upload in the avatars bucket under the account''s own folder'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END;
$_$;


--
-- Name: profiles_validate_personal_fields(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.profiles_validate_personal_fields() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $$
BEGIN
  IF NEW.time_zone IS NOT NULL
     AND (TG_OP = 'INSERT' OR NEW.time_zone IS DISTINCT FROM OLD.time_zone)
     AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_timezone_names WHERE name = NEW.time_zone) THEN
    RAISE EXCEPTION 'profiles.time_zone must be an IANA time zone name'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.birth_date IS NOT NULL AND NEW.birth_date > current_date THEN
    RAISE EXCEPTION 'profiles.birth_date cannot be in the future'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END;
$$;


--
-- Name: update_updated_at(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.update_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: announcements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.announcements (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    course_id character varying,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: assignment_rubrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.assignment_rubrics (
    assignment_id uuid NOT NULL,
    rubric_id uuid NOT NULL,
    attached_at timestamp with time zone DEFAULT now() NOT NULL,
    attached_by uuid
);


--
-- Name: assignment_submissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.assignment_submissions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assignment_id uuid NOT NULL,
    student_id uuid NOT NULL,
    content text,
    file_url text,
    submitted_at timestamp with time zone DEFAULT now() NOT NULL,
    status character varying(20) DEFAULT 'submitted'::character varying NOT NULL,
    grade integer,
    feedback text,
    graded_by uuid,
    graded_at timestamp with time zone,
    file_bucket text,
    file_path text,
    file_name text,
    CONSTRAINT assignment_submissions_file_all_or_none CHECK ((((file_bucket IS NULL) AND (file_path IS NULL) AND (file_name IS NULL)) OR ((file_bucket IS NOT NULL) AND (file_path IS NOT NULL) AND (file_name IS NOT NULL)))),
    CONSTRAINT assignment_submissions_grade_nonneg CHECK (((grade IS NULL) OR (grade >= 0))),
    CONSTRAINT assignment_submissions_status_check CHECK (((status)::text = ANY (ARRAY[('submitted'::character varying)::text, ('graded'::character varying)::text, ('returned'::character varying)::text])))
);


--
-- Name: assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.assignments (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    chapter_id character varying NOT NULL,
    max_score integer DEFAULT 100 NOT NULL,
    due_date timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT assignments_max_score_positive CHECK ((max_score > 0))
);


--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_logs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid,
    action character varying(50) NOT NULL,
    resource_type character varying(50) NOT NULL,
    resource_id text NOT NULL,
    details jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: certificates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.certificates (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    course_id character varying,
    issued_at timestamp with time zone,
    certificate_number character varying(50),
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    teacher_approved_at timestamp with time zone,
    teacher_approved_by uuid,
    admin_approved_at timestamp with time zone,
    admin_approved_by uuid,
    cohort_id uuid,
    archived_course_title text,
    grading_scheme text,
    pass_threshold numeric(5,2),
    official_code text,
    official_score numeric(5,2),
    graded_via text,
    school_name text,
    school_city text,
    student_name text,
    teacher_name text,
    course_title text,
    organization_id uuid,
    with_honors boolean DEFAULT false NOT NULL,
    academic_hours integer,
    CONSTRAINT certificates_academic_hours_check CHECK ((academic_hours > 0)),
    CONSTRAINT certificates_status_check CHECK (((status)::text = ANY (ARRAY[('pending'::character varying)::text, ('teacher_approved'::character varying)::text, ('approved'::character varying)::text, ('rejected'::character varying)::text]))),
    CONSTRAINT ck_certificates_graded_via CHECK (((graded_via IS NULL) OR (graded_via = ANY (ARRAY['computed'::text, 'override'::text, 'completion'::text])))),
    CONSTRAINT ck_certificates_one_official_grade CHECK (((
CASE
    WHEN (official_code IS NULL) THEN 0
    ELSE 1
END +
CASE
    WHEN (official_score IS NULL) THEN 0
    ELSE 1
END) <= 1))
);


--
-- Name: COLUMN certificates.with_honors; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.certificates.with_honors IS 'Frozen at approval: the course offered honors and the official grade was in the top band. Never recomputed. See 20261107040000.';


--
-- Name: chapter_blocks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.chapter_blocks (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    chapter_id character varying NOT NULL,
    block_type character varying(20) NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    quiz_id uuid,
    assignment_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    file_bucket character varying(50),
    file_path text,
    file_name character varying(255),
    CONSTRAINT chapter_blocks_block_type_check CHECK (((block_type)::text = ANY (ARRAY[('text'::character varying)::text, ('quiz'::character varying)::text, ('assignment'::character varying)::text, ('file'::character varying)::text])))
);


--
-- Name: chapter_notes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.chapter_notes (
    user_id uuid NOT NULL,
    chapter_id character varying NOT NULL,
    body text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chapter_notes_body_check CHECK (((char_length(body) >= 1) AND (char_length(body) <= 10000)))
);


--
-- Name: chapter_progress; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.chapter_progress (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    chapter_id character varying NOT NULL,
    completed_at timestamp with time zone DEFAULT now(),
    completed_by uuid,
    completion_type character varying(20) DEFAULT 'self'::character varying NOT NULL,
    completed boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chapter_progress_completion_type_check CHECK (((completion_type)::text = ANY ((ARRAY['self'::character varying, 'teacher'::character varying, 'quiz'::character varying, 'excused'::character varying])::text[])))
);


--
-- Name: chapters; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.chapters (
    id character varying NOT NULL,
    module_id character varying,
    title character varying NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    chapter_type character varying(20) DEFAULT 'reading'::character varying NOT NULL,
    requires_completion boolean DEFAULT false NOT NULL,
    is_locked boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    course_id character varying NOT NULL,
    CONSTRAINT chapters_chapter_type_check CHECK (((chapter_type)::text = ANY (ARRAY[('reading'::character varying)::text, ('quiz'::character varying)::text, ('exam'::character varying)::text, ('assignment'::character varying)::text])))
);


--
-- Name: COLUMN chapters.order_index; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.chapters.order_index IS 'For a lesson in no module: its place in the course, in the sequence it shares with modules.order_index. For a lesson in a module: its order among that module''s lessons only. See app/services/course_structure.build_spine.';


--
-- Name: cohort_courses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cohort_courses (
    cohort_id uuid NOT NULL,
    course_id text NOT NULL,
    added_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: cohorts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cohorts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    start_date timestamp with time zone NOT NULL,
    end_date timestamp with time zone NOT NULL,
    enrollment_start timestamp with time zone,
    enrollment_end timestamp with time zone,
    status character varying(20) DEFAULT 'upcoming'::character varying NOT NULL,
    max_students integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by uuid,
    organization_id uuid NOT NULL,
    CONSTRAINT cohorts_status_check CHECK (((status)::text = ANY (ARRAY[('upcoming'::character varying)::text, ('active'::character varying)::text, ('completed'::character varying)::text, ('archived'::character varying)::text])))
);


--
-- Name: content_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.content_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    entity_type text NOT NULL,
    entity_id text NOT NULL,
    field text NOT NULL,
    locale text NOT NULL,
    text text NOT NULL,
    origin text NOT NULL,
    status text DEFAULT 'ok'::text NOT NULL,
    source_hash text,
    source_locale text,
    source_version_id uuid,
    authored_by uuid,
    attempts integer DEFAULT 0 NOT NULL,
    superseded_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    review_reason text,
    translator_version smallint DEFAULT 0 NOT NULL,
    CONSTRAINT content_versions_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT content_versions_origin_check CHECK ((origin = ANY (ARRAY['human'::text, 'mt'::text]))),
    CONSTRAINT content_versions_status_check CHECK ((status = ANY (ARRAY['ok'::text, 'needs_review'::text, 'failed'::text, 'failed_permanent'::text])))
);


--
-- Name: course_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.course_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    course_id character varying NOT NULL,
    event_type character varying(30) DEFAULT 'other'::character varying NOT NULL,
    event_date timestamp with time zone NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    meeting_url character varying(2048),
    recording_url character varying(2048),
    duration_minutes integer,
    series_id uuid,
    reminded_at timestamp with time zone,
    time_zone character varying(64),
    chapter_id character varying,
    CONSTRAINT course_events_duration_minutes_check CHECK (((duration_minutes IS NULL) OR ((duration_minutes >= 1) AND (duration_minutes <= 1440))))
);


--
-- Name: course_prerequisites; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.course_prerequisites (
    course_id character varying NOT NULL,
    prerequisite_course_id character varying NOT NULL,
    CONSTRAINT course_prerequisites_check CHECK (((course_id)::text <> (prerequisite_course_id)::text))
);


--
-- Name: course_reviews; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.course_reviews (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    course_id character varying NOT NULL,
    rating integer NOT NULL,
    comment text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT course_reviews_rating_check CHECK (((rating >= 1) AND (rating <= 5)))
);


--
-- Name: courses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.courses (
    id character varying NOT NULL,
    image_url character varying,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone,
    status text DEFAULT 'draft'::text NOT NULL,
    enrollment_start timestamp with time zone,
    enrollment_end timestamp with time zone,
    quiz_weight integer DEFAULT 40 NOT NULL,
    assignment_weight integer DEFAULT 60 NOT NULL,
    participation_weight integer DEFAULT 0 NOT NULL,
    deleted_at timestamp with time zone,
    source_locale character varying(8) DEFAULT 'ru'::character varying NOT NULL,
    access_mode text DEFAULT 'public'::text NOT NULL,
    grading_scheme text DEFAULT 'letter'::text NOT NULL,
    pass_threshold numeric(5,2) DEFAULT 70 NOT NULL,
    academic_hours integer,
    ai_policy text DEFAULT 'ai_with_disclosure'::text NOT NULL,
    translations_checked_at timestamp with time zone,
    organization_id uuid NOT NULL,
    with_honors boolean DEFAULT false NOT NULL,
    CONSTRAINT chk_courses_status CHECK ((status = ANY (ARRAY['draft'::text, 'publishing'::text, 'published'::text]))),
    CONSTRAINT ck_courses_participation_retired CHECK ((participation_weight = 0)),
    CONSTRAINT ck_courses_scheme_threshold CHECK (((grading_scheme <> 'five_point'::text) OR (pass_threshold <= (75)::numeric))),
    CONSTRAINT ck_courses_weights_sum_100 CHECK ((((quiz_weight + assignment_weight) + participation_weight) = 100)),
    CONSTRAINT courses_academic_hours_check CHECK ((academic_hours > 0)),
    CONSTRAINT courses_access_mode_check CHECK ((access_mode = ANY (ARRAY['public'::text, 'institute'::text]))),
    CONSTRAINT courses_ai_policy_check CHECK ((ai_policy = ANY (ARRAY['ai_forbidden'::text, 'ai_with_disclosure'::text, 'ai_open'::text]))),
    CONSTRAINT courses_grading_scheme_check CHECK ((grading_scheme = ANY (ARRAY['pass_fail'::text, 'percent'::text, 'five_point'::text, 'letter'::text]))),
    CONSTRAINT courses_pass_threshold_check CHECK (((pass_threshold >= (0)::numeric) AND (pass_threshold <= (100)::numeric))),
    CONSTRAINT courses_source_locale_check CHECK (((source_locale)::text = ANY (ARRAY['ru'::text, 'en'::text, 'de'::text, 'uk'::text])))
);


--
-- Name: COLUMN courses.with_honors; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.courses.with_honors IS 'Teacher switch: a top-band official grade earns «with honors» on the certificate. Ignored for pass_fail and percent. See 20261107040000.';


--
-- Name: daily_challenge_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_challenge_attempts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    question_id uuid NOT NULL,
    challenge_date date NOT NULL,
    is_archive boolean DEFAULT false NOT NULL,
    selected_option_id uuid,
    is_correct boolean NOT NULL,
    streak_after integer,
    submitted_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT daily_challenge_attempts_check CHECK (((NOT is_archive) OR (streak_after IS NULL)))
);


--
-- Name: daily_challenge_options; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_challenge_options (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    question_id uuid NOT NULL,
    is_correct boolean DEFAULT false NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT daily_challenge_options_order_index_check CHECK (((order_index >= 0) AND (order_index <= 5)))
);


--
-- Name: daily_challenge_question_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_challenge_question_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    question_id uuid,
    event_type text NOT NULL,
    generation_run_id uuid,
    actor_id uuid,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT dc_q_events_type_check CHECK ((event_type = ANY (ARRAY['status_change'::text, 'rejected'::text, 'published'::text, 'scheduled'::text, 'unscheduled'::text, 'ai_generated'::text, 'ai_critique'::text, 'ai_synthesis'::text, 'scripture_validated'::text, 'doctrinally_reviewed'::text, 'bilingually_reviewed'::text, 'pilot_summary'::text, 'bilingual_edit'::text])))
);


--
-- Name: daily_challenge_questions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_challenge_questions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    question_type text NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    rejected boolean DEFAULT false NOT NULL,
    rejection_reason text,
    rejected_by uuid,
    rejected_at timestamp with time zone,
    published_at timestamp with time zone,
    published_by uuid,
    created_by uuid,
    bible_book text NOT NULL,
    bible_chapter integer NOT NULL,
    bible_verse_from integer,
    bible_verse_to integer,
    category text,
    source_locale text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT daily_challenge_questions_bible_chapter_check CHECK ((bible_chapter > 0)),
    CONSTRAINT daily_challenge_questions_bible_verse_from_check CHECK (((bible_verse_from IS NULL) OR (bible_verse_from > 0))),
    CONSTRAINT daily_challenge_questions_check CHECK (((bible_verse_to IS NULL) OR ((bible_verse_from IS NOT NULL) AND (bible_verse_to >= bible_verse_from)))),
    CONSTRAINT daily_challenge_questions_question_type_check CHECK ((question_type = ANY (ARRAY['multiple_choice'::text, 'true_false'::text]))),
    CONSTRAINT daily_challenge_questions_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'scripture_validated'::text, 'doctrinally_reviewed'::text, 'bilingually_reviewed'::text, 'pilot_passed'::text, 'published'::text, 'archived'::text])))
);


--
-- Name: daily_challenge_schedule; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_challenge_schedule (
    challenge_date date NOT NULL,
    question_id uuid NOT NULL,
    scheduled_by uuid,
    scheduled_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: daily_challenge_streaks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.daily_challenge_streaks (
    user_id uuid NOT NULL,
    current_streak integer DEFAULT 0 NOT NULL,
    longest_streak integer DEFAULT 0 NOT NULL,
    last_engaged_date date,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT daily_challenge_streaks_current_streak_check CHECK ((current_streak >= 0)),
    CONSTRAINT daily_challenge_streaks_longest_streak_check CHECK ((longest_streak >= 0))
);


--
-- Name: dmca_complaints; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.dmca_complaints (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    complainant_name text NOT NULL,
    complainant_email text NOT NULL,
    complainant_organization text,
    work_described text NOT NULL,
    material_location text NOT NULL,
    uploaded_by uuid,
    uploader_notified_at timestamp with time zone,
    status text DEFAULT 'received'::text NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by uuid,
    resolution_note text,
    strike_number integer,
    CONSTRAINT chk_dmca_complaints_resolved_together CHECK (((resolved_at IS NULL) = (resolved_by IS NULL))),
    CONSTRAINT chk_dmca_complaints_status CHECK ((status = ANY (ARRAY['received'::text, 'upheld'::text, 'rejected'::text, 'withdrawn'::text]))),
    CONSTRAINT chk_dmca_complaints_strike_is_upheld CHECK (((strike_number IS NULL) OR (status = 'upheld'::text)))
);


--
-- Name: enrollments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.enrollments (
    id character varying NOT NULL,
    user_id uuid NOT NULL,
    course_id character varying NOT NULL,
    enrolled_at timestamp with time zone DEFAULT now(),
    progress integer DEFAULT 0 NOT NULL,
    cohort_id uuid,
    CONSTRAINT enrollments_progress_range CHECK (((progress >= 0) AND (progress <= 100)))
);


--
-- Name: grade_exemptions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.grade_exemptions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    student_id uuid NOT NULL,
    course_id text NOT NULL,
    item_type text NOT NULL,
    item_id uuid NOT NULL,
    reason text,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    chapter_id text NOT NULL,
    CONSTRAINT grade_exemptions_item_type_check CHECK ((item_type = ANY (ARRAY['quiz'::text, 'assignment'::text])))
);


--
-- Name: grade_sheet_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.grade_sheet_rows (
    sheet_id uuid NOT NULL,
    student_id uuid NOT NULL,
    result_state text NOT NULL,
    official_code text,
    official_score numeric(5,2),
    is_override boolean DEFAULT false NOT NULL,
    student_name text,
    CONSTRAINT ck_grade_sheet_rows_one_grade CHECK (((
CASE
    WHEN (official_code IS NULL) THEN 0
    ELSE 1
END +
CASE
    WHEN (official_score IS NULL) THEN 0
    ELSE 1
END) <= 1)),
    CONSTRAINT grade_sheet_rows_result_state_check CHECK ((result_state = ANY (ARRAY['pass'::text, 'fail'::text, 'completion_pass'::text, 'not_attested'::text])))
);


--
-- Name: grade_sheets; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.grade_sheets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    course_id text NOT NULL,
    cohort_id uuid,
    cohort_name text,
    grading_scheme text NOT NULL,
    pass_threshold numeric(5,2),
    finalized_at timestamp with time zone DEFAULT now() NOT NULL,
    finalized_by uuid,
    reopened_at timestamp with time zone,
    reopened_by uuid,
    reopen_reason text,
    superseded_at timestamp with time zone,
    corrects_sheet_id uuid,
    correction_reason text,
    locale text DEFAULT 'en'::text NOT NULL,
    course_title text,
    school_name text,
    school_city text,
    teacher_name text,
    academic_hours integer,
    cohort_start timestamp with time zone,
    cohort_end timestamp with time zone,
    organization_id uuid NOT NULL,
    CONSTRAINT ck_grade_sheets_reopen_is_deliberate CHECK (((reopened_at IS NULL) OR ((reopened_at >= finalized_at) AND (reopen_reason IS NOT NULL))))
);


--
-- Name: invitations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.invitations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    email text NOT NULL,
    role text NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    invited_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    accepted_at timestamp with time zone,
    expires_at timestamp with time zone DEFAULT (now() + '7 days'::interval) NOT NULL,
    organization_id uuid NOT NULL,
    scope text DEFAULT 'organization'::text NOT NULL,
    course_id character varying,
    fulfilled_at timestamp with time zone,
    age_attested_at timestamp with time zone,
    age_attested_by uuid,
    token_hash text NOT NULL,
    mailed_at timestamp with time zone,
    unanswered_noticed_at timestamp with time zone,
    CONSTRAINT chk_invitations_age_attested_together CHECK (((age_attested_at IS NULL) = (age_attested_by IS NULL))),
    CONSTRAINT chk_invitations_course_matches_scope CHECK ((((scope = 'course'::text) AND (course_id IS NOT NULL)) OR ((scope <> 'course'::text) AND (course_id IS NULL)))),
    CONSTRAINT chk_invitations_fulfilled_at_matches_status CHECK (((status = 'fulfilled'::text) = (fulfilled_at IS NOT NULL))),
    CONSTRAINT chk_invitations_scope CHECK ((scope = ANY (ARRAY['platform'::text, 'organization'::text, 'course'::text]))),
    CONSTRAINT invitations_role_check CHECK ((role = ANY (ARRAY['teacher'::text, 'student'::text]))),
    CONSTRAINT invitations_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'accepted'::text, 'revoked'::text, 'fulfilled'::text])))
);


--
-- Name: legal_acceptances; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.legal_acceptances (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid,
    document_slug text NOT NULL,
    version text NOT NULL,
    locale text NOT NULL,
    content_sha256 text NOT NULL,
    accepted_at timestamp with time zone DEFAULT now() NOT NULL,
    ip text,
    subject_hash text
);


--
-- Name: COLUMN legal_acceptances.user_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.legal_acceptances.user_id IS 'Who accepted. NULL once the account is gone — the row survives the person.';


--
-- Name: COLUMN legal_acceptances.subject_hash; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.legal_acceptances.subject_hash IS 'Set only when the account is deleted: sha256 of the account id, hex. Links a deleted person''s rows to each other and to nothing else.';


--
-- Name: legal_notices_seen; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.legal_notices_seen (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    document_slug text NOT NULL,
    version text NOT NULL,
    seen_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE legal_notices_seen; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.legal_notices_seen IS 'Who has been told about a notice-only version of a document. Not consent.';


--
-- Name: modules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.modules (
    id character varying NOT NULL,
    course_id character varying NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    due_date timestamp with time zone,
    deleted_at timestamp with time zone
);


--
-- Name: COLUMN modules.order_index; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.modules.order_index IS 'This module''s place in its course, in the one sequence it shares with the course''s lessons that sit in no module (compared directly with their chapters.order_index). See app/services/course_structure.build_spine.';


--
-- Name: notifications; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notifications (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    type character varying(50) NOT NULL,
    title character varying(255) NOT NULL,
    message text NOT NULL,
    link character varying(500),
    is_read boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    meta jsonb
);


--
-- Name: org_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.org_settings (
    school_name_ru text,
    school_name_en text,
    city text,
    default_grading_scheme text DEFAULT 'letter'::text NOT NULL,
    default_pass_threshold numeric(5,2) DEFAULT 70 NOT NULL,
    grade_bands jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    organization_id uuid NOT NULL,
    time_zone text,
    CONSTRAINT org_settings_default_grading_scheme_check CHECK ((default_grading_scheme = ANY (ARRAY['pass_fail'::text, 'percent'::text, 'five_point'::text, 'letter'::text]))),
    CONSTRAINT org_settings_default_pass_threshold_check CHECK (((default_pass_threshold >= (0)::numeric) AND (default_pass_threshold <= (100)::numeric)))
);


--
-- Name: organization_members; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.organization_members (
    user_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    role text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    joined_at timestamp with time zone DEFAULT now() NOT NULL,
    invited_by uuid,
    joined_via text NOT NULL,
    CONSTRAINT organization_members_joined_via_check CHECK ((joined_via = ANY (ARRAY['invitation'::text, 'join_link'::text, 'appointment'::text, 'migration'::text]))),
    CONSTRAINT organization_members_role_check CHECK ((role = ANY (ARRAY['director'::text, 'teacher'::text, 'student'::text]))),
    CONSTRAINT organization_members_status_check CHECK ((status = ANY (ARRAY['active'::text, 'suspended'::text])))
);


--
-- Name: TABLE organization_members; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.organization_members IS 'One row per (person, organization). The role is held here; profiles.role mirrors the highest active one (see mirror_profile_role). Written only by the backend; a client reads its own rows.';


--
-- Name: organizations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.organizations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    slug text NOT NULL,
    public_name text NOT NULL,
    legal_name text,
    country text,
    status text DEFAULT 'approved'::text NOT NULL,
    created_by uuid,
    verified_at timestamp with time zone,
    verified_by uuid,
    verification_basis text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    description text,
    logo_url text,
    website_url text,
    show_member_count boolean DEFAULT true NOT NULL,
    CONSTRAINT organizations_description_length_check CHECK (((description IS NULL) OR (char_length(description) <= 280))),
    CONSTRAINT organizations_slug_shape_check CHECK ((slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'::text)),
    CONSTRAINT organizations_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'verified'::text, 'suspended'::text]))),
    CONSTRAINT organizations_website_url_https_check CHECK (((website_url IS NULL) OR (website_url ~ '^https://'::text)))
);


--
-- Name: profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.profiles (
    id uuid NOT NULL,
    email text NOT NULL,
    full_name text,
    role text DEFAULT 'student'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone,
    avatar_url text,
    preferred_locale character varying(8) DEFAULT 'en'::character varying NOT NULL,
    calendar_ical_min_iat bigint,
    deactivated_at timestamp with time zone,
    locale_source text DEFAULT 'default'::text NOT NULL,
    organization_id uuid,
    onboarding_completed_at timestamp with time zone,
    time_zone text,
    time_zone_source text DEFAULT 'default'::text NOT NULL,
    phone text,
    birth_date date,
    country_code text,
    region text,
    city text,
    church text,
    email_off jsonb DEFAULT '[]'::jsonb NOT NULL,
    deleted_at timestamp with time zone,
    CONSTRAINT chk_profiles_role CHECK ((role = ANY (ARRAY['admin'::text, 'director'::text, 'teacher'::text, 'student'::text]))),
    CONSTRAINT profiles_birth_date_floor_check CHECK (((birth_date IS NULL) OR (birth_date >= '1900-01-01'::date))),
    CONSTRAINT profiles_country_code_check CHECK (((country_code IS NULL) OR (country_code ~ '^[A-Z]{2}$'::text))),
    CONSTRAINT profiles_deleted_is_deactivated_check CHECK (((deleted_at IS NULL) OR (deactivated_at IS NOT NULL))),
    CONSTRAINT profiles_email_off_check CHECK (((jsonb_typeof(email_off) = 'array'::text) AND (email_off <@ '["work_returned", "certificate_decided", "session_starting", "deadline_moved", "announcement"]'::jsonb))),
    CONSTRAINT profiles_locale_source_check CHECK ((locale_source = ANY (ARRAY['default'::text, 'detected'::text, 'chosen'::text]))),
    CONSTRAINT profiles_personal_text_lengths_check CHECK ((((time_zone IS NULL) OR ((char_length(time_zone) >= 1) AND (char_length(time_zone) <= 64))) AND ((phone IS NULL) OR ((char_length(phone) >= 4) AND (char_length(phone) <= 32))) AND ((region IS NULL) OR ((char_length(region) >= 1) AND (char_length(region) <= 100))) AND ((city IS NULL) OR ((char_length(city) >= 1) AND (char_length(city) <= 100))) AND ((church IS NULL) OR ((char_length(church) >= 1) AND (char_length(church) <= 200))))),
    CONSTRAINT profiles_preferred_locale_check CHECK (((preferred_locale)::text = ANY (ARRAY['ru'::text, 'en'::text, 'de'::text, 'uk'::text]))),
    CONSTRAINT profiles_time_zone_source_check CHECK ((time_zone_source = ANY (ARRAY['default'::text, 'detected'::text, 'chosen'::text])))
)
WITH (autovacuum_vacuum_threshold='25', autovacuum_analyze_threshold='25');


--
-- Name: COLUMN profiles.role; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.profiles.role IS 'The most this account may do anywhere: admin (platform staff, set only by the admin route) or the highest active organization_members.role, kept by mirror_profile_role(). Which organization: organization_members.';


--
-- Name: COLUMN profiles.organization_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.profiles.organization_id IS 'Deprecated 2026-10-03: membership lives in organization_members. Still written (when empty) by the phase-2 backend so the previous release keeps working on rollback; dropped in phase 4 of the same plan.';


--
-- Name: COLUMN profiles.deleted_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.profiles.deleted_at IS 'Set when the owner deleted the account themselves (DELETE /users/me); always together with deactivated_at. Others are shown «Deleted user» with no email or photo; the owner may restore it through a link emailed to the account''s address. See 20261016130000.';


--
-- Name: quiz_answers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quiz_answers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    attempt_id uuid NOT NULL,
    question_id uuid NOT NULL,
    selected_option_id uuid,
    text_answer text,
    is_correct boolean,
    points_earned integer DEFAULT 0 NOT NULL,
    grader_comment text,
    graded_at timestamp with time zone,
    graded_by uuid
)
WITH (autovacuum_vacuum_threshold='25', autovacuum_analyze_threshold='25');


--
-- Name: quiz_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quiz_attempts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    quiz_id uuid NOT NULL,
    user_id uuid NOT NULL,
    score integer,
    max_score integer,
    passed boolean,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT quiz_attempts_max_score_nonneg CHECK (((max_score IS NULL) OR (max_score >= 0))),
    CONSTRAINT quiz_attempts_score_nonneg CHECK (((score IS NULL) OR (score >= 0)))
)
WITH (autovacuum_vacuum_threshold='10', autovacuum_analyze_threshold='10');


--
-- Name: quiz_extra_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quiz_extra_attempts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    quiz_id uuid NOT NULL,
    user_id uuid NOT NULL,
    extra_attempts integer DEFAULT 1 NOT NULL,
    granted_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: quiz_options; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quiz_options (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    question_id uuid NOT NULL,
    is_correct boolean DEFAULT false NOT NULL,
    order_index integer DEFAULT 0 NOT NULL
);


--
-- Name: quiz_questions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quiz_questions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    quiz_id uuid NOT NULL,
    question_type character varying(20) DEFAULT 'multiple_choice'::character varying NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    points integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    min_words integer,
    CONSTRAINT quiz_questions_min_words_nonneg CHECK (((min_words IS NULL) OR (min_words >= 0))),
    CONSTRAINT quiz_questions_points_range CHECK (((points >= 1) AND (points <= 100))),
    CONSTRAINT quiz_questions_question_type_check CHECK (((question_type)::text = ANY (ARRAY[('multiple_choice'::character varying)::text, ('true_false'::character varying)::text, ('short_answer'::character varying)::text, ('essay'::character varying)::text])))
);


--
-- Name: quizzes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.quizzes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    chapter_id character varying NOT NULL,
    passing_score integer DEFAULT 70 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    quiz_type character varying(20) DEFAULT 'quiz'::character varying NOT NULL,
    max_attempts integer,
    CONSTRAINT quizzes_max_attempts_positive CHECK (((max_attempts IS NULL) OR (max_attempts > 0))),
    CONSTRAINT quizzes_passing_score_range CHECK (((passing_score >= 0) AND (passing_score <= 100))),
    CONSTRAINT quizzes_quiz_type_check CHECK (((quiz_type)::text = ANY (ARRAY[('quiz'::character varying)::text, ('exam'::character varying)::text])))
);


--
-- Name: rubric_criteria; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.rubric_criteria (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    rubric_id uuid NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    title text NOT NULL,
    description text,
    archived_at timestamp with time zone
);


--
-- Name: rubric_levels; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.rubric_levels (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    criterion_id uuid NOT NULL,
    order_index integer DEFAULT 0 NOT NULL,
    label text NOT NULL,
    points integer DEFAULT 0 NOT NULL,
    description text,
    archived_at timestamp with time zone,
    CONSTRAINT rubric_levels_points_range CHECK (((points >= 0) AND (points <= 1000)))
);


--
-- Name: rubric_marks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.rubric_marks (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    submission_id uuid NOT NULL,
    criterion_id uuid NOT NULL,
    level_id uuid NOT NULL,
    comment text,
    marked_by uuid,
    marked_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: rubrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.rubrics (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    course_id text NOT NULL,
    title text NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    archived_at timestamp with time zone
);


--
-- Name: staged_content_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.staged_content_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    entity_type text NOT NULL,
    entity_id text NOT NULL,
    field text NOT NULL,
    locale text NOT NULL,
    course_id character varying NOT NULL,
    text text NOT NULL,
    origin text NOT NULL,
    status text DEFAULT 'ok'::text NOT NULL,
    review_reason text,
    source_hash text,
    source_locale text,
    authored_by uuid,
    attempts integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    translator_version smallint DEFAULT 0 NOT NULL,
    CONSTRAINT staged_content_versions_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT staged_content_versions_origin_check CHECK ((origin = ANY (ARRAY['human'::text, 'mt'::text]))),
    CONSTRAINT staged_content_versions_status_check CHECK ((status = ANY (ARRAY['ok'::text, 'needs_review'::text, 'failed'::text, 'failed_permanent'::text])))
);


--
-- Name: student_grades; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.student_grades (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    student_id uuid NOT NULL,
    course_id character varying NOT NULL,
    comment text,
    graded_by uuid,
    graded_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    cohort_id uuid,
    override_code text,
    override_score numeric(5,2),
    computed_score numeric(5,2),
    reason text,
    CONSTRAINT ck_student_grades_one_override CHECK (((
CASE
    WHEN (override_code IS NULL) THEN 0
    ELSE 1
END +
CASE
    WHEN (override_score IS NULL) THEN 0
    ELSE 1
END) <= 1)),
    CONSTRAINT student_grades_override_code_check CHECK ((override_code = ANY (ARRAY['pass'::text, 'fail'::text, '5'::text, '4'::text, '3'::text, '2'::text, 'A'::text, 'B'::text, 'C'::text, 'D'::text, 'F'::text]))),
    CONSTRAINT student_grades_override_score_check CHECK (((override_score >= (0)::numeric) AND (override_score <= (100)::numeric)))
);


--
-- Name: submission_declarations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.submission_declarations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    submission_id uuid NOT NULL,
    policy text NOT NULL,
    statement text NOT NULL,
    ai_use text NOT NULL,
    accepted_at timestamp with time zone DEFAULT now() NOT NULL,
    ip text,
    CONSTRAINT submission_declarations_ai_use_check CHECK ((ai_use = ANY (ARRAY['none'::text, 'assisted'::text]))),
    CONSTRAINT submission_declarations_policy_check CHECK ((policy = ANY (ARRAY['ai_forbidden'::text, 'ai_with_disclosure'::text, 'ai_open'::text])))
);


--
-- Name: translation_jobs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.translation_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    course_id text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    enqueued_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    attempts integer DEFAULT 0 NOT NULL,
    last_error text,
    requested_by uuid,
    CONSTRAINT translation_jobs_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT translation_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'processing'::text, 'done'::text, 'failed'::text, 'failed_permanent'::text])))
);


--
-- Name: worker_leases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.worker_leases (
    name text NOT NULL,
    holder uuid NOT NULL,
    expires_at timestamp with time zone NOT NULL
);


--
-- Name: announcements announcements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.announcements
    ADD CONSTRAINT announcements_pkey PRIMARY KEY (id);


--
-- Name: assignment_rubrics assignment_rubrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_rubrics
    ADD CONSTRAINT assignment_rubrics_pkey PRIMARY KEY (assignment_id);


--
-- Name: assignment_submissions assignment_submissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_submissions
    ADD CONSTRAINT assignment_submissions_pkey PRIMARY KEY (id);


--
-- Name: assignments assignments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignments
    ADD CONSTRAINT assignments_pkey PRIMARY KEY (id);


--
-- Name: audit_logs audit_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_pkey PRIMARY KEY (id);


--
-- Name: certificates certificates_certificate_number_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_certificate_number_key UNIQUE (certificate_number);


--
-- Name: certificates certificates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_pkey PRIMARY KEY (id);


--
-- Name: certificates certificates_user_course_unique; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_user_course_unique UNIQUE (user_id, course_id);


--
-- Name: chapter_blocks chapter_blocks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_blocks
    ADD CONSTRAINT chapter_blocks_pkey PRIMARY KEY (id);


--
-- Name: chapter_notes chapter_notes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_notes
    ADD CONSTRAINT chapter_notes_pkey PRIMARY KEY (user_id, chapter_id);


--
-- Name: chapter_progress chapter_progress_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_progress
    ADD CONSTRAINT chapter_progress_pkey PRIMARY KEY (id);


--
-- Name: chapter_progress chapter_progress_user_id_chapter_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_progress
    ADD CONSTRAINT chapter_progress_user_id_chapter_id_key UNIQUE (user_id, chapter_id);


--
-- Name: chapters chapters_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapters
    ADD CONSTRAINT chapters_pkey PRIMARY KEY (id);


--
-- Name: cohort_courses cohort_courses_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cohort_courses
    ADD CONSTRAINT cohort_courses_pkey PRIMARY KEY (cohort_id, course_id);


--
-- Name: cohorts cohorts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cohorts
    ADD CONSTRAINT cohorts_pkey PRIMARY KEY (id);


--
-- Name: content_versions content_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content_versions
    ADD CONSTRAINT content_versions_pkey PRIMARY KEY (id);


--
-- Name: course_events course_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_events
    ADD CONSTRAINT course_events_pkey PRIMARY KEY (id);


--
-- Name: course_prerequisites course_prerequisites_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_prerequisites
    ADD CONSTRAINT course_prerequisites_pkey PRIMARY KEY (course_id, prerequisite_course_id);


--
-- Name: course_reviews course_reviews_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_reviews
    ADD CONSTRAINT course_reviews_pkey PRIMARY KEY (id);


--
-- Name: course_reviews course_reviews_user_id_course_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_reviews
    ADD CONSTRAINT course_reviews_user_id_course_id_key UNIQUE (user_id, course_id);


--
-- Name: courses courses_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.courses
    ADD CONSTRAINT courses_pkey PRIMARY KEY (id);


--
-- Name: daily_challenge_attempts daily_challenge_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_attempts
    ADD CONSTRAINT daily_challenge_attempts_pkey PRIMARY KEY (id);


--
-- Name: daily_challenge_options daily_challenge_options_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_options
    ADD CONSTRAINT daily_challenge_options_pkey PRIMARY KEY (id);


--
-- Name: daily_challenge_question_events daily_challenge_question_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_question_events
    ADD CONSTRAINT daily_challenge_question_events_pkey PRIMARY KEY (id);


--
-- Name: daily_challenge_questions daily_challenge_questions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_questions
    ADD CONSTRAINT daily_challenge_questions_pkey PRIMARY KEY (id);


--
-- Name: daily_challenge_schedule daily_challenge_schedule_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_schedule
    ADD CONSTRAINT daily_challenge_schedule_pkey PRIMARY KEY (challenge_date);


--
-- Name: daily_challenge_streaks daily_challenge_streaks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_streaks
    ADD CONSTRAINT daily_challenge_streaks_pkey PRIMARY KEY (user_id);


--
-- Name: dmca_complaints dmca_complaints_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.dmca_complaints
    ADD CONSTRAINT dmca_complaints_pkey PRIMARY KEY (id);


--
-- Name: enrollments enrollments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_pkey PRIMARY KEY (id);


--
-- Name: grade_exemptions grade_exemptions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_exemptions
    ADD CONSTRAINT grade_exemptions_pkey PRIMARY KEY (id);


--
-- Name: grade_exemptions grade_exemptions_student_id_item_type_item_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_exemptions
    ADD CONSTRAINT grade_exemptions_student_id_item_type_item_id_key UNIQUE (student_id, item_type, item_id);


--
-- Name: grade_sheet_rows grade_sheet_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheet_rows
    ADD CONSTRAINT grade_sheet_rows_pkey PRIMARY KEY (sheet_id, student_id);


--
-- Name: grade_sheets grade_sheets_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_pkey PRIMARY KEY (id);


--
-- Name: invitations invitations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invitations
    ADD CONSTRAINT invitations_pkey PRIMARY KEY (id);


--
-- Name: legal_acceptances legal_acceptances_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legal_acceptances
    ADD CONSTRAINT legal_acceptances_pkey PRIMARY KEY (id);


--
-- Name: legal_notices_seen legal_notices_seen_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legal_notices_seen
    ADD CONSTRAINT legal_notices_seen_pkey PRIMARY KEY (id);


--
-- Name: modules modules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.modules
    ADD CONSTRAINT modules_pkey PRIMARY KEY (id);


--
-- Name: notifications notifications_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_pkey PRIMARY KEY (id);


--
-- Name: org_settings org_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.org_settings
    ADD CONSTRAINT org_settings_pkey PRIMARY KEY (organization_id);


--
-- Name: organization_members organization_members_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_members
    ADD CONSTRAINT organization_members_pkey PRIMARY KEY (user_id, organization_id);


--
-- Name: organizations organizations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_pkey PRIMARY KEY (id);


--
-- Name: organizations organizations_public_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_public_name_key UNIQUE (public_name);


--
-- Name: organizations organizations_slug_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_slug_key UNIQUE (slug);


--
-- Name: profiles profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.profiles
    ADD CONSTRAINT profiles_pkey PRIMARY KEY (id);


--
-- Name: quiz_answers quiz_answers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_answers
    ADD CONSTRAINT quiz_answers_pkey PRIMARY KEY (id);


--
-- Name: quiz_attempts quiz_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_attempts
    ADD CONSTRAINT quiz_attempts_pkey PRIMARY KEY (id);


--
-- Name: quiz_extra_attempts quiz_extra_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_extra_attempts
    ADD CONSTRAINT quiz_extra_attempts_pkey PRIMARY KEY (id);


--
-- Name: quiz_options quiz_options_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_options
    ADD CONSTRAINT quiz_options_pkey PRIMARY KEY (id);


--
-- Name: quiz_questions quiz_questions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_questions
    ADD CONSTRAINT quiz_questions_pkey PRIMARY KEY (id);


--
-- Name: quizzes quizzes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quizzes
    ADD CONSTRAINT quizzes_pkey PRIMARY KEY (id);


--
-- Name: rubric_criteria rubric_criteria_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_criteria
    ADD CONSTRAINT rubric_criteria_pkey PRIMARY KEY (id);


--
-- Name: rubric_levels rubric_levels_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_levels
    ADD CONSTRAINT rubric_levels_pkey PRIMARY KEY (id);


--
-- Name: rubric_marks rubric_marks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_marks
    ADD CONSTRAINT rubric_marks_pkey PRIMARY KEY (id);


--
-- Name: rubrics rubrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubrics
    ADD CONSTRAINT rubrics_pkey PRIMARY KEY (id);


--
-- Name: staged_content_versions staged_content_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.staged_content_versions
    ADD CONSTRAINT staged_content_versions_pkey PRIMARY KEY (id);


--
-- Name: student_grades student_grades_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_grades
    ADD CONSTRAINT student_grades_pkey PRIMARY KEY (id);


--
-- Name: submission_declarations submission_declarations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.submission_declarations
    ADD CONSTRAINT submission_declarations_pkey PRIMARY KEY (id);


--
-- Name: translation_jobs translation_jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.translation_jobs
    ADD CONSTRAINT translation_jobs_pkey PRIMARY KEY (id);


--
-- Name: worker_leases worker_leases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.worker_leases
    ADD CONSTRAINT worker_leases_pkey PRIMARY KEY (name);


--
-- Name: legal_acceptances uq_legal_acceptances_user_doc_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legal_acceptances
    ADD CONSTRAINT uq_legal_acceptances_user_doc_version UNIQUE (user_id, document_slug, version);


--
-- Name: legal_notices_seen uq_legal_notices_seen_user_doc_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legal_notices_seen
    ADD CONSTRAINT uq_legal_notices_seen_user_doc_version UNIQUE (user_id, document_slug, version);


--
-- Name: rubric_marks uq_rubric_marks_submission_criterion; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_marks
    ADD CONSTRAINT uq_rubric_marks_submission_criterion UNIQUE (submission_id, criterion_id);


--
-- Name: submission_declarations uq_submission_declarations_submission; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.submission_declarations
    ADD CONSTRAINT uq_submission_declarations_submission UNIQUE (submission_id);


--
-- Name: idx_profiles_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_profiles_email ON public.profiles USING btree (email);


--
-- Name: idx_profiles_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_profiles_role ON public.profiles USING btree (role);


--
-- Name: idx_quiz_attempts_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_quiz_attempts_user_id ON public.quiz_attempts USING btree (user_id);


--
-- Name: idx_quiz_options_question_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_quiz_options_question_id ON public.quiz_options USING btree (question_id);


--
-- Name: idx_quiz_questions_quiz_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_quiz_questions_quiz_id ON public.quiz_questions USING btree (quiz_id);


--
-- Name: idx_student_grades_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_student_grades_course_id ON public.student_grades USING btree (course_id);


--
-- Name: idx_submissions_student_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_submissions_student_id ON public.assignment_submissions USING btree (student_id);


--
-- Name: ix_announcements_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_announcements_course_id ON public.announcements USING btree (course_id);


--
-- Name: ix_announcements_created_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_announcements_created_by ON public.announcements USING btree (created_by);


--
-- Name: ix_assignment_rubrics_rubric; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignment_rubrics_rubric ON public.assignment_rubrics USING btree (rubric_id);


--
-- Name: ix_assignment_submissions_assignment_student_submitted; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignment_submissions_assignment_student_submitted ON public.assignment_submissions USING btree (assignment_id, student_id, submitted_at DESC);


--
-- Name: ix_assignment_submissions_graded_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignment_submissions_graded_by ON public.assignment_submissions USING btree (graded_by);


--
-- Name: ix_assignments_chapter_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_assignments_chapter_id ON public.assignments USING btree (chapter_id);


--
-- Name: ix_audit_logs_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_logs_action ON public.audit_logs USING btree (action);


--
-- Name: ix_audit_logs_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_logs_created_at ON public.audit_logs USING btree (created_at);


--
-- Name: ix_audit_logs_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_logs_user_id ON public.audit_logs USING btree (user_id);


--
-- Name: ix_certificates_admin_approved_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_certificates_admin_approved_by ON public.certificates USING btree (admin_approved_by) WHERE (admin_approved_by IS NOT NULL);


--
-- Name: ix_certificates_cohort_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_certificates_cohort_id ON public.certificates USING btree (cohort_id) WHERE (cohort_id IS NOT NULL);


--
-- Name: ix_certificates_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_certificates_course_id ON public.certificates USING btree (course_id) WHERE (course_id IS NOT NULL);


--
-- Name: ix_certificates_organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_certificates_organization_id ON public.certificates USING btree (organization_id);


--
-- Name: ix_certificates_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_certificates_status ON public.certificates USING btree (status);


--
-- Name: ix_certificates_teacher_approved_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_certificates_teacher_approved_by ON public.certificates USING btree (teacher_approved_by) WHERE (teacher_approved_by IS NOT NULL);


--
-- Name: ix_chapter_blocks_assignment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_blocks_assignment_id ON public.chapter_blocks USING btree (assignment_id);


--
-- Name: ix_chapter_blocks_chapter_id_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_blocks_chapter_id_order ON public.chapter_blocks USING btree (chapter_id, order_index);


--
-- Name: ix_chapter_blocks_quiz_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_blocks_quiz_id ON public.chapter_blocks USING btree (quiz_id);


--
-- Name: ix_chapter_notes_chapter_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_notes_chapter_id ON public.chapter_notes USING btree (chapter_id);


--
-- Name: ix_chapter_progress_chapter_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_progress_chapter_id ON public.chapter_progress USING btree (chapter_id);


--
-- Name: ix_chapter_progress_chapter_user_completed; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_progress_chapter_user_completed ON public.chapter_progress USING btree (chapter_id, user_id) WHERE completed;


--
-- Name: ix_chapter_progress_completed_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapter_progress_completed_by ON public.chapter_progress USING btree (completed_by) WHERE (completed_by IS NOT NULL);


--
-- Name: ix_chapters_course_id_order_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapters_course_id_order_active ON public.chapters USING btree (course_id, order_index) WHERE (deleted_at IS NULL);


--
-- Name: ix_chapters_module_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_chapters_module_id ON public.chapters USING btree (module_id);


--
-- Name: ix_cohort_courses_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_cohort_courses_course_id ON public.cohort_courses USING btree (course_id);


--
-- Name: ix_cohorts_created_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_cohorts_created_by ON public.cohorts USING btree (created_by);


--
-- Name: ix_cohorts_organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_cohorts_organization_id ON public.cohorts USING btree (organization_id);


--
-- Name: ix_content_versions_active_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_active_lookup ON public.content_versions USING btree (entity_type, entity_id, locale) WHERE ((superseded_by IS NULL) AND (status = 'ok'::text));


--
-- Name: ix_content_versions_authored_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_authored_by ON public.content_versions USING btree (authored_by) WHERE (authored_by IS NOT NULL);


--
-- Name: ix_content_versions_entity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_entity ON public.content_versions USING btree (entity_type, entity_id);


--
-- Name: ix_content_versions_needs_review; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_needs_review ON public.content_versions USING btree (locale, created_at DESC) WHERE ((superseded_by IS NULL) AND (status = 'needs_review'::text));


--
-- Name: ix_content_versions_prunable; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_prunable ON public.content_versions USING btree (updated_at) WHERE ((origin = 'mt'::text) AND (superseded_by IS NOT NULL));


--
-- Name: ix_content_versions_source_version; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_source_version ON public.content_versions USING btree (source_version_id) WHERE (source_version_id IS NOT NULL);


--
-- Name: ix_content_versions_stale_translator; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_stale_translator ON public.content_versions USING btree (translator_version) WHERE ((superseded_by IS NULL) AND (origin = 'mt'::text));


--
-- Name: ix_content_versions_superseded_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_superseded_by ON public.content_versions USING btree (superseded_by) WHERE (superseded_by IS NOT NULL);


--
-- Name: ix_content_versions_twin_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_content_versions_twin_lookup ON public.content_versions USING btree (source_hash, locale) WHERE ((superseded_by IS NULL) AND (status = 'ok'::text) AND (source_hash IS NOT NULL));


--
-- Name: ix_course_events_chapter_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_events_chapter_id ON public.course_events USING btree (chapter_id) WHERE (chapter_id IS NOT NULL);


--
-- Name: ix_course_events_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_events_course_id ON public.course_events USING btree (course_id);


--
-- Name: ix_course_events_series_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_events_series_id ON public.course_events USING btree (series_id) WHERE (series_id IS NOT NULL);


--
-- Name: ix_course_events_unreminded; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_events_unreminded ON public.course_events USING btree (event_date) WHERE (reminded_at IS NULL);


--
-- Name: ix_course_prerequisites_prerequisite_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_prerequisites_prerequisite_course_id ON public.course_prerequisites USING btree (prerequisite_course_id);


--
-- Name: ix_course_reviews_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_course_reviews_course_id ON public.course_reviews USING btree (course_id);


--
-- Name: ix_courses_created_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_created_by ON public.courses USING btree (created_by);


--
-- Name: ix_courses_deleted_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_deleted_at ON public.courses USING btree (deleted_at) WHERE (deleted_at IS NOT NULL);


--
-- Name: ix_courses_organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_organization_id ON public.courses USING btree (organization_id);


--
-- Name: ix_courses_translations_checked; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_courses_translations_checked ON public.courses USING btree (translations_checked_at NULLS FIRST) WHERE ((deleted_at IS NULL) AND (status = ANY (ARRAY['published'::text, 'publishing'::text])));


--
-- Name: ix_dc_attempts_question; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_attempts_question ON public.daily_challenge_attempts USING btree (question_id);


--
-- Name: ix_dc_attempts_selected_option_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_attempts_selected_option_id ON public.daily_challenge_attempts USING btree (selected_option_id) WHERE (selected_option_id IS NOT NULL);


--
-- Name: ix_dc_attempts_user_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_attempts_user_date ON public.daily_challenge_attempts USING btree (user_id, challenge_date DESC);


--
-- Name: ix_dc_options_question; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_options_question ON public.daily_challenge_options USING btree (question_id, order_index);


--
-- Name: ix_dc_q_events_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_q_events_actor_id ON public.daily_challenge_question_events USING btree (actor_id) WHERE (actor_id IS NOT NULL);


--
-- Name: ix_dc_q_events_generation_run; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_q_events_generation_run ON public.daily_challenge_question_events USING btree (generation_run_id, created_at) WHERE (generation_run_id IS NOT NULL);


--
-- Name: ix_dc_q_events_question_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_q_events_question_created ON public.daily_challenge_question_events USING btree (question_id, created_at);


--
-- Name: ix_dc_questions_created_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_questions_created_by ON public.daily_challenge_questions USING btree (created_by) WHERE (created_by IS NOT NULL);


--
-- Name: ix_dc_questions_publishable; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_questions_publishable ON public.daily_challenge_questions USING btree (published_at) WHERE ((status = 'published'::text) AND (rejected = false));


--
-- Name: ix_dc_questions_published_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_questions_published_by ON public.daily_challenge_questions USING btree (published_by) WHERE (published_by IS NOT NULL);


--
-- Name: ix_dc_questions_rejected_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_questions_rejected_by ON public.daily_challenge_questions USING btree (rejected_by) WHERE (rejected_by IS NOT NULL);


--
-- Name: ix_dc_questions_scripture; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_questions_scripture ON public.daily_challenge_questions USING btree (bible_book, bible_chapter, bible_verse_from);


--
-- Name: ix_dc_questions_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_questions_status_created ON public.daily_challenge_questions USING btree (status, created_at DESC) WHERE ((rejected = false) AND (status <> 'archived'::text));


--
-- Name: ix_dc_schedule_question; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_schedule_question ON public.daily_challenge_schedule USING btree (question_id);


--
-- Name: ix_dc_schedule_scheduled_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_schedule_scheduled_by ON public.daily_challenge_schedule USING btree (scheduled_by) WHERE (scheduled_by IS NOT NULL);


--
-- Name: ix_dc_streaks_last_engaged; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dc_streaks_last_engaged ON public.daily_challenge_streaks USING btree (last_engaged_date) WHERE (current_streak >= 1);


--
-- Name: ix_dmca_complaints_received_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dmca_complaints_received_at ON public.dmca_complaints USING btree (received_at);


--
-- Name: ix_dmca_complaints_uploaded_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dmca_complaints_uploaded_by ON public.dmca_complaints USING btree (uploaded_by);


--
-- Name: ix_enrollments_cohort_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_cohort_id ON public.enrollments USING btree (cohort_id) WHERE (cohort_id IS NOT NULL);


--
-- Name: ix_enrollments_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_course_id ON public.enrollments USING btree (course_id);


--
-- Name: ix_enrollments_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_enrollments_user_id ON public.enrollments USING btree (user_id);


--
-- Name: ix_grade_exemptions_chapter; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_exemptions_chapter ON public.grade_exemptions USING btree (student_id, chapter_id);


--
-- Name: ix_grade_exemptions_student_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_exemptions_student_course ON public.grade_exemptions USING btree (student_id, course_id);


--
-- Name: ix_grade_sheets_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_sheets_course ON public.grade_sheets USING btree (course_id);


--
-- Name: ix_grade_sheets_organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_grade_sheets_organization_id ON public.grade_sheets USING btree (organization_id);


--
-- Name: invitations_token_hash_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX invitations_token_hash_key ON public.invitations USING btree (token_hash);


--
-- Name: ix_invitations_email_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invitations_email_role ON public.invitations USING btree (email, role, created_at DESC);


--
-- Name: ix_invitations_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invitations_course_id ON public.invitations USING btree (course_id) WHERE (course_id IS NOT NULL);


--
-- Name: ix_invitations_one_pending_per_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_invitations_one_pending_per_scope ON public.invitations USING btree (organization_id, email, role, scope, COALESCE(course_id, ''::character varying)) WHERE (status = 'pending'::text);


--
-- Name: ix_invitations_organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invitations_organization_id ON public.invitations USING btree (organization_id);


--
-- Name: ix_legal_acceptances_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_legal_acceptances_user ON public.legal_acceptances USING btree (user_id);


--
-- Name: ix_legal_notices_seen_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_legal_notices_seen_user ON public.legal_notices_seen USING btree (user_id);


--
-- Name: ix_modules_course_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_modules_course_id ON public.modules USING btree (course_id);


--
-- Name: ix_notifications_user_id_is_read; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_user_id_is_read ON public.notifications USING btree (user_id, is_read);


--
-- Name: ix_organization_members_org_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_organization_members_org_role ON public.organization_members USING btree (organization_id, role) WHERE (status = 'active'::text);


--
-- Name: ix_profiles_organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_profiles_organization_id ON public.profiles USING btree (organization_id);


--
-- Name: ix_quiz_answers_attempt_question; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_quiz_answers_attempt_question ON public.quiz_answers USING btree (attempt_id, question_id);


--
-- Name: ix_quiz_answers_graded_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_answers_graded_at ON public.quiz_answers USING btree (graded_at);


--
-- Name: ix_quiz_answers_graded_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_answers_graded_by ON public.quiz_answers USING btree (graded_by) WHERE (graded_by IS NOT NULL);


--
-- Name: ix_quiz_answers_question_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_answers_question_id ON public.quiz_answers USING btree (question_id);


--
-- Name: ix_quiz_answers_selected_option_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_answers_selected_option_id ON public.quiz_answers USING btree (selected_option_id);


--
-- Name: ix_quiz_attempts_quiz_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_attempts_quiz_id ON public.quiz_attempts USING btree (quiz_id);


--
-- Name: ix_quiz_attempts_quiz_user_completed; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_attempts_quiz_user_completed ON public.quiz_attempts USING btree (quiz_id, user_id) WHERE (completed_at IS NOT NULL);


--
-- Name: ix_quiz_extra_attempts_quiz_user; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_quiz_extra_attempts_quiz_user ON public.quiz_extra_attempts USING btree (quiz_id, user_id);


--
-- Name: ix_quiz_extra_attempts_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quiz_extra_attempts_user_id ON public.quiz_extra_attempts USING btree (user_id);


--
-- Name: ix_quizzes_chapter_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_quizzes_chapter_id ON public.quizzes USING btree (chapter_id);


--
-- Name: ix_rubric_criteria_rubric; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_rubric_criteria_rubric ON public.rubric_criteria USING btree (rubric_id, order_index);


--
-- Name: ix_rubric_levels_criterion; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_rubric_levels_criterion ON public.rubric_levels USING btree (criterion_id, order_index);


--
-- Name: ix_rubric_marks_submission; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_rubric_marks_submission ON public.rubric_marks USING btree (submission_id);


--
-- Name: ix_rubrics_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_rubrics_course ON public.rubrics USING btree (course_id);


--
-- Name: ix_staged_content_versions_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_staged_content_versions_course ON public.staged_content_versions USING btree (course_id);


--
-- Name: ix_staged_content_versions_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_staged_content_versions_created ON public.staged_content_versions USING btree (created_at);


--
-- Name: ix_staged_content_versions_entity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_staged_content_versions_entity ON public.staged_content_versions USING btree (entity_type, entity_id);


--
-- Name: ix_student_grades_cohort_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_grades_cohort_id ON public.student_grades USING btree (cohort_id) WHERE (cohort_id IS NOT NULL);


--
-- Name: ix_student_grades_graded_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_student_grades_graded_by ON public.student_grades USING btree (graded_by);


--
-- Name: ix_translation_jobs_course; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_translation_jobs_course ON public.translation_jobs USING btree (course_id, enqueued_at DESC);


--
-- Name: ix_translation_jobs_processing; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_translation_jobs_processing ON public.translation_jobs USING btree (started_at) WHERE (status = 'processing'::text);


--
-- Name: ix_translation_jobs_queued; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_translation_jobs_queued ON public.translation_jobs USING btree (enqueued_at) WHERE (status = 'queued'::text);


--
-- Name: ix_translation_jobs_requested_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_translation_jobs_requested_by ON public.translation_jobs USING btree (requested_by) WHERE (requested_by IS NOT NULL);


--
-- Name: student_grades_student_course_cohort_unique; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX student_grades_student_course_cohort_unique ON public.student_grades USING btree (student_id, course_id, cohort_id) NULLS NOT DISTINCT;


--
-- Name: uniq_content_versions_active; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uniq_content_versions_active ON public.content_versions USING btree (entity_type, entity_id, field, locale) WHERE (superseded_by IS NULL);


--
-- Name: uniq_dc_attempts_live_per_day; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uniq_dc_attempts_live_per_day ON public.daily_challenge_attempts USING btree (user_id, challenge_date) WHERE (is_archive = false);


--
-- Name: uniq_staged_content_versions_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uniq_staged_content_versions_key ON public.staged_content_versions USING btree (entity_type, entity_id, field, locale);


--
-- Name: uq_enrollment_user_course_cohort; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_enrollment_user_course_cohort ON public.enrollments USING btree (user_id, course_id, COALESCE(cohort_id, '00000000-0000-0000-0000-000000000000'::uuid));


--
-- Name: uq_grade_sheets_active; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_grade_sheets_active ON public.grade_sheets USING btree (course_id, COALESCE(cohort_id, '00000000-0000-0000-0000-000000000000'::uuid)) WHERE (superseded_at IS NULL);


--
-- Name: content_versions content_versions_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER content_versions_updated_at BEFORE UPDATE ON public.content_versions FOR EACH ROW EXECUTE FUNCTION public.content_versions_set_updated_at();


--
-- Name: daily_challenge_schedule dc_schedule_publishable_guard; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER dc_schedule_publishable_guard BEFORE INSERT OR UPDATE OF question_id ON public.daily_challenge_schedule FOR EACH ROW EXECUTE FUNCTION public.dc_schedule_assert_publishable();


--
-- Name: announcements trg_announcements_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_announcements_updated_at BEFORE UPDATE ON public.announcements FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: assignments trg_assignments_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_assignments_updated_at BEFORE UPDATE ON public.assignments FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: chapter_blocks trg_chapter_blocks_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_chapter_blocks_updated_at BEFORE UPDATE ON public.chapter_blocks FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: cohorts trg_cohorts_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_cohorts_updated_at BEFORE UPDATE ON public.cohorts FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: courses trg_courses_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_courses_updated_at BEFORE UPDATE ON public.courses FOR EACH ROW EXECUTE FUNCTION public.courses_touch_updated_at();


--
-- Name: enrollments trg_enrollments_fulfil_invitations; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_enrollments_fulfil_invitations AFTER INSERT OR UPDATE OF user_id, course_id ON public.enrollments FOR EACH ROW EXECUTE FUNCTION public.fulfil_invitations_after_change();


--
-- Name: invitations trg_invitations_created_fulfil; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_invitations_created_fulfil AFTER INSERT ON public.invitations FOR EACH ROW WHEN ((new.status = 'pending'::text)) EXECUTE FUNCTION public.fulfil_invitations_after_change();


--
-- Name: organization_members trg_organization_members_fulfil_invitations; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_organization_members_fulfil_invitations AFTER INSERT OR UPDATE ON public.organization_members FOR EACH ROW WHEN ((new.status = 'active'::text)) EXECUTE FUNCTION public.fulfil_invitations_after_change();


--
-- Name: organization_members trg_organization_members_mirror_profile_role; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_organization_members_mirror_profile_role AFTER INSERT OR DELETE OR UPDATE ON public.organization_members FOR EACH ROW EXECUTE FUNCTION public.organization_members_mirror_profile_role();


--
-- Name: profiles trg_profiles_deleted_anonymise_consent; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_deleted_anonymise_consent BEFORE DELETE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.anonymise_legal_acceptances();


--
-- Name: profiles trg_profiles_changed_fulfil_invitations; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_changed_fulfil_invitations AFTER UPDATE OF role, organization_id, email ON public.profiles FOR EACH ROW WHEN (((old.role IS DISTINCT FROM new.role) OR (old.organization_id IS DISTINCT FROM new.organization_id) OR (old.email IS DISTINCT FROM new.email))) EXECUTE FUNCTION public.fulfil_invitations_after_change();


--
-- Name: profiles trg_profiles_created_fulfil_invitations; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_created_fulfil_invitations AFTER INSERT ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.fulfil_invitations_after_change();


--
-- Name: profiles trg_profiles_protect_immutable_fields; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_protect_immutable_fields BEFORE UPDATE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.profiles_protect_immutable_fields();


--
-- Name: profiles trg_profiles_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_updated_at BEFORE UPDATE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: profiles trg_profiles_validate_personal_fields; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_profiles_validate_personal_fields BEFORE INSERT OR UPDATE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.profiles_validate_personal_fields();


--
-- Name: quizzes trg_quizzes_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_quizzes_updated_at BEFORE UPDATE ON public.quizzes FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: course_reviews trg_reviews_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_reviews_updated_at BEFORE UPDATE ON public.course_reviews FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: student_grades trg_student_grades_updated_at; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_student_grades_updated_at BEFORE UPDATE ON public.student_grades FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();


--
-- Name: announcements announcements_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.announcements
    ADD CONSTRAINT announcements_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: announcements announcements_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.announcements
    ADD CONSTRAINT announcements_created_by_fkey FOREIGN KEY (created_by) REFERENCES auth.users(id);


--
-- Name: assignment_rubrics assignment_rubrics_assignment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_rubrics
    ADD CONSTRAINT assignment_rubrics_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES public.assignments(id) ON DELETE CASCADE;


--
-- Name: assignment_rubrics assignment_rubrics_attached_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_rubrics
    ADD CONSTRAINT assignment_rubrics_attached_by_fkey FOREIGN KEY (attached_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: assignment_rubrics assignment_rubrics_rubric_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_rubrics
    ADD CONSTRAINT assignment_rubrics_rubric_id_fkey FOREIGN KEY (rubric_id) REFERENCES public.rubrics(id) ON DELETE CASCADE;


--
-- Name: assignment_submissions assignment_submissions_assignment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_submissions
    ADD CONSTRAINT assignment_submissions_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES public.assignments(id) ON DELETE CASCADE;


--
-- Name: assignment_submissions assignment_submissions_graded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_submissions
    ADD CONSTRAINT assignment_submissions_graded_by_fkey FOREIGN KEY (graded_by) REFERENCES auth.users(id) ON DELETE SET NULL;


--
-- Name: assignment_submissions assignment_submissions_student_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignment_submissions
    ADD CONSTRAINT assignment_submissions_student_id_fkey FOREIGN KEY (student_id) REFERENCES auth.users(id) ON DELETE CASCADE;


--
-- Name: assignments assignments_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.assignments
    ADD CONSTRAINT assignments_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE CASCADE;


--
-- Name: certificates certificates_admin_approved_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_admin_approved_by_fkey FOREIGN KEY (admin_approved_by) REFERENCES auth.users(id) ON DELETE SET NULL;


--
-- Name: certificates certificates_cohort_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_cohort_id_fkey FOREIGN KEY (cohort_id) REFERENCES public.cohorts(id) ON DELETE SET NULL;


--
-- Name: certificates certificates_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE SET NULL;


--
-- Name: certificates certificates_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE SET NULL;


--
-- Name: certificates certificates_teacher_approved_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_teacher_approved_by_fkey FOREIGN KEY (teacher_approved_by) REFERENCES auth.users(id) ON DELETE SET NULL;


--
-- Name: certificates certificates_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.certificates
    ADD CONSTRAINT certificates_user_id_fkey FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;


--
-- Name: chapter_blocks chapter_blocks_assignment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_blocks
    ADD CONSTRAINT chapter_blocks_assignment_id_fkey FOREIGN KEY (assignment_id) REFERENCES public.assignments(id) ON DELETE SET NULL;


--
-- Name: chapter_blocks chapter_blocks_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_blocks
    ADD CONSTRAINT chapter_blocks_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE CASCADE;


--
-- Name: chapter_blocks chapter_blocks_quiz_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_blocks
    ADD CONSTRAINT chapter_blocks_quiz_id_fkey FOREIGN KEY (quiz_id) REFERENCES public.quizzes(id) ON DELETE SET NULL;


--
-- Name: chapter_notes chapter_notes_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_notes
    ADD CONSTRAINT chapter_notes_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE CASCADE;


--
-- Name: chapter_notes chapter_notes_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_notes
    ADD CONSTRAINT chapter_notes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: chapter_progress chapter_progress_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_progress
    ADD CONSTRAINT chapter_progress_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE CASCADE;


--
-- Name: chapter_progress chapter_progress_completed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_progress
    ADD CONSTRAINT chapter_progress_completed_by_fkey FOREIGN KEY (completed_by) REFERENCES auth.users(id);


--
-- Name: chapter_progress chapter_progress_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapter_progress
    ADD CONSTRAINT chapter_progress_user_id_fkey FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;


--
-- Name: chapters chapters_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapters
    ADD CONSTRAINT chapters_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: chapters chapters_module_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.chapters
    ADD CONSTRAINT chapters_module_id_fkey FOREIGN KEY (module_id) REFERENCES public.modules(id) ON DELETE SET NULL;


--
-- Name: cohort_courses cohort_courses_cohort_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cohort_courses
    ADD CONSTRAINT cohort_courses_cohort_id_fkey FOREIGN KEY (cohort_id) REFERENCES public.cohorts(id) ON DELETE CASCADE;


--
-- Name: cohort_courses cohort_courses_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cohort_courses
    ADD CONSTRAINT cohort_courses_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: cohorts cohorts_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cohorts
    ADD CONSTRAINT cohorts_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: cohorts cohorts_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cohorts
    ADD CONSTRAINT cohorts_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: content_versions content_versions_authored_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content_versions
    ADD CONSTRAINT content_versions_authored_by_fkey FOREIGN KEY (authored_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: content_versions content_versions_source_version_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content_versions
    ADD CONSTRAINT content_versions_source_version_id_fkey FOREIGN KEY (source_version_id) REFERENCES public.content_versions(id) ON DELETE SET NULL;


--
-- Name: content_versions content_versions_superseded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content_versions
    ADD CONSTRAINT content_versions_superseded_by_fkey FOREIGN KEY (superseded_by) REFERENCES public.content_versions(id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;


--
-- Name: course_events course_events_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_events
    ADD CONSTRAINT course_events_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE SET NULL;


--
-- Name: course_events course_events_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_events
    ADD CONSTRAINT course_events_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: course_prerequisites course_prerequisites_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_prerequisites
    ADD CONSTRAINT course_prerequisites_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: course_prerequisites course_prerequisites_prerequisite_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_prerequisites
    ADD CONSTRAINT course_prerequisites_prerequisite_course_id_fkey FOREIGN KEY (prerequisite_course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: course_reviews course_reviews_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_reviews
    ADD CONSTRAINT course_reviews_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: course_reviews course_reviews_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.course_reviews
    ADD CONSTRAINT course_reviews_user_id_fkey FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;


--
-- Name: courses courses_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.courses
    ADD CONSTRAINT courses_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: courses courses_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.courses
    ADD CONSTRAINT courses_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: daily_challenge_attempts daily_challenge_attempts_question_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_attempts
    ADD CONSTRAINT daily_challenge_attempts_question_id_fkey FOREIGN KEY (question_id) REFERENCES public.daily_challenge_questions(id) ON DELETE CASCADE;


--
-- Name: daily_challenge_attempts daily_challenge_attempts_selected_option_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_attempts
    ADD CONSTRAINT daily_challenge_attempts_selected_option_id_fkey FOREIGN KEY (selected_option_id) REFERENCES public.daily_challenge_options(id) ON DELETE SET NULL;


--
-- Name: daily_challenge_attempts daily_challenge_attempts_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_attempts
    ADD CONSTRAINT daily_challenge_attempts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: daily_challenge_options daily_challenge_options_question_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_options
    ADD CONSTRAINT daily_challenge_options_question_id_fkey FOREIGN KEY (question_id) REFERENCES public.daily_challenge_questions(id) ON DELETE CASCADE;


--
-- Name: daily_challenge_question_events daily_challenge_question_events_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_question_events
    ADD CONSTRAINT daily_challenge_question_events_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: daily_challenge_question_events daily_challenge_question_events_question_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_question_events
    ADD CONSTRAINT daily_challenge_question_events_question_id_fkey FOREIGN KEY (question_id) REFERENCES public.daily_challenge_questions(id) ON DELETE CASCADE;


--
-- Name: daily_challenge_questions daily_challenge_questions_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_questions
    ADD CONSTRAINT daily_challenge_questions_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: daily_challenge_questions daily_challenge_questions_published_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_questions
    ADD CONSTRAINT daily_challenge_questions_published_by_fkey FOREIGN KEY (published_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: daily_challenge_questions daily_challenge_questions_rejected_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_questions
    ADD CONSTRAINT daily_challenge_questions_rejected_by_fkey FOREIGN KEY (rejected_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: daily_challenge_schedule daily_challenge_schedule_question_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_schedule
    ADD CONSTRAINT daily_challenge_schedule_question_id_fkey FOREIGN KEY (question_id) REFERENCES public.daily_challenge_questions(id) ON DELETE RESTRICT;


--
-- Name: daily_challenge_schedule daily_challenge_schedule_scheduled_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_schedule
    ADD CONSTRAINT daily_challenge_schedule_scheduled_by_fkey FOREIGN KEY (scheduled_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: daily_challenge_streaks daily_challenge_streaks_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.daily_challenge_streaks
    ADD CONSTRAINT daily_challenge_streaks_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: enrollments enrollments_cohort_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_cohort_id_fkey FOREIGN KEY (cohort_id) REFERENCES public.cohorts(id) ON DELETE SET NULL;


--
-- Name: dmca_complaints dmca_complaints_resolved_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.dmca_complaints
    ADD CONSTRAINT dmca_complaints_resolved_by_fkey FOREIGN KEY (resolved_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: dmca_complaints dmca_complaints_uploaded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.dmca_complaints
    ADD CONSTRAINT dmca_complaints_uploaded_by_fkey FOREIGN KEY (uploaded_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: enrollments enrollments_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: enrollments enrollments_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.enrollments
    ADD CONSTRAINT enrollments_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: grade_exemptions grade_exemptions_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_exemptions
    ADD CONSTRAINT grade_exemptions_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE CASCADE;


--
-- Name: grade_exemptions grade_exemptions_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_exemptions
    ADD CONSTRAINT grade_exemptions_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: grade_exemptions grade_exemptions_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_exemptions
    ADD CONSTRAINT grade_exemptions_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: grade_sheet_rows grade_sheet_rows_sheet_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheet_rows
    ADD CONSTRAINT grade_sheet_rows_sheet_id_fkey FOREIGN KEY (sheet_id) REFERENCES public.grade_sheets(id) ON DELETE CASCADE;


--
-- Name: grade_sheets grade_sheets_cohort_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_cohort_id_fkey FOREIGN KEY (cohort_id) REFERENCES public.cohorts(id) ON DELETE RESTRICT;


--
-- Name: grade_sheets grade_sheets_corrects_sheet_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_corrects_sheet_id_fkey FOREIGN KEY (corrects_sheet_id) REFERENCES public.grade_sheets(id) ON DELETE SET NULL;


--
-- Name: grade_sheets grade_sheets_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: grade_sheets grade_sheets_finalized_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_finalized_by_fkey FOREIGN KEY (finalized_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: grade_sheets grade_sheets_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: grade_sheets grade_sheets_reopened_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.grade_sheets
    ADD CONSTRAINT grade_sheets_reopened_by_fkey FOREIGN KEY (reopened_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: invitations invitations_age_attested_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invitations
    ADD CONSTRAINT invitations_age_attested_by_fkey FOREIGN KEY (age_attested_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: invitations invitations_invited_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invitations
    ADD CONSTRAINT invitations_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: invitations invitations_invited_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invitations
    ADD CONSTRAINT invitations_invited_by_fkey FOREIGN KEY (invited_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: invitations invitations_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invitations
    ADD CONSTRAINT invitations_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: legal_acceptances legal_acceptances_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legal_acceptances
    ADD CONSTRAINT legal_acceptances_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: legal_notices_seen legal_notices_seen_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legal_notices_seen
    ADD CONSTRAINT legal_notices_seen_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: modules modules_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.modules
    ADD CONSTRAINT modules_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: notifications notifications_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: org_settings org_settings_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.org_settings
    ADD CONSTRAINT org_settings_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: org_settings org_settings_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.org_settings
    ADD CONSTRAINT org_settings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: organization_members organization_members_invited_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_members
    ADD CONSTRAINT organization_members_invited_by_fkey FOREIGN KEY (invited_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: organization_members organization_members_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_members
    ADD CONSTRAINT organization_members_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;


--
-- Name: organization_members organization_members_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_members
    ADD CONSTRAINT organization_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: organizations organizations_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: organizations organizations_verified_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_verified_by_fkey FOREIGN KEY (verified_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: profiles profiles_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.profiles
    ADD CONSTRAINT profiles_id_fkey FOREIGN KEY (id) REFERENCES auth.users(id) ON DELETE CASCADE;


--
-- Name: profiles profiles_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.profiles
    ADD CONSTRAINT profiles_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE SET NULL;


--
-- Name: quiz_answers quiz_answers_attempt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_answers
    ADD CONSTRAINT quiz_answers_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES public.quiz_attempts(id) ON DELETE CASCADE;


--
-- Name: quiz_answers quiz_answers_graded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_answers
    ADD CONSTRAINT quiz_answers_graded_by_fkey FOREIGN KEY (graded_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: quiz_answers quiz_answers_question_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_answers
    ADD CONSTRAINT quiz_answers_question_id_fkey FOREIGN KEY (question_id) REFERENCES public.quiz_questions(id) ON DELETE CASCADE;


--
-- Name: quiz_answers quiz_answers_selected_option_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_answers
    ADD CONSTRAINT quiz_answers_selected_option_id_fkey FOREIGN KEY (selected_option_id) REFERENCES public.quiz_options(id) ON DELETE SET NULL;


--
-- Name: quiz_attempts quiz_attempts_quiz_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_attempts
    ADD CONSTRAINT quiz_attempts_quiz_id_fkey FOREIGN KEY (quiz_id) REFERENCES public.quizzes(id) ON DELETE CASCADE;


--
-- Name: quiz_attempts quiz_attempts_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_attempts
    ADD CONSTRAINT quiz_attempts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: quiz_extra_attempts quiz_extra_attempts_quiz_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_extra_attempts
    ADD CONSTRAINT quiz_extra_attempts_quiz_id_fkey FOREIGN KEY (quiz_id) REFERENCES public.quizzes(id) ON DELETE CASCADE;


--
-- Name: quiz_extra_attempts quiz_extra_attempts_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_extra_attempts
    ADD CONSTRAINT quiz_extra_attempts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.profiles(id) ON DELETE CASCADE;


--
-- Name: quiz_options quiz_options_question_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_options
    ADD CONSTRAINT quiz_options_question_id_fkey FOREIGN KEY (question_id) REFERENCES public.quiz_questions(id) ON DELETE CASCADE;


--
-- Name: quiz_questions quiz_questions_quiz_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quiz_questions
    ADD CONSTRAINT quiz_questions_quiz_id_fkey FOREIGN KEY (quiz_id) REFERENCES public.quizzes(id) ON DELETE CASCADE;


--
-- Name: quizzes quizzes_chapter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.quizzes
    ADD CONSTRAINT quizzes_chapter_id_fkey FOREIGN KEY (chapter_id) REFERENCES public.chapters(id) ON DELETE CASCADE;


--
-- Name: rubric_criteria rubric_criteria_rubric_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_criteria
    ADD CONSTRAINT rubric_criteria_rubric_id_fkey FOREIGN KEY (rubric_id) REFERENCES public.rubrics(id) ON DELETE CASCADE;


--
-- Name: rubric_levels rubric_levels_criterion_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_levels
    ADD CONSTRAINT rubric_levels_criterion_id_fkey FOREIGN KEY (criterion_id) REFERENCES public.rubric_criteria(id) ON DELETE CASCADE;


--
-- Name: rubric_marks rubric_marks_criterion_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_marks
    ADD CONSTRAINT rubric_marks_criterion_id_fkey FOREIGN KEY (criterion_id) REFERENCES public.rubric_criteria(id) ON DELETE CASCADE;


--
-- Name: rubric_marks rubric_marks_level_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_marks
    ADD CONSTRAINT rubric_marks_level_id_fkey FOREIGN KEY (level_id) REFERENCES public.rubric_levels(id) ON DELETE RESTRICT;


--
-- Name: rubric_marks rubric_marks_marked_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_marks
    ADD CONSTRAINT rubric_marks_marked_by_fkey FOREIGN KEY (marked_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: rubric_marks rubric_marks_submission_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubric_marks
    ADD CONSTRAINT rubric_marks_submission_id_fkey FOREIGN KEY (submission_id) REFERENCES public.assignment_submissions(id) ON DELETE CASCADE;


--
-- Name: rubrics rubrics_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubrics
    ADD CONSTRAINT rubrics_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: rubrics rubrics_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.rubrics
    ADD CONSTRAINT rubrics_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: staged_content_versions staged_content_versions_authored_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.staged_content_versions
    ADD CONSTRAINT staged_content_versions_authored_by_fkey FOREIGN KEY (authored_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: staged_content_versions staged_content_versions_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.staged_content_versions
    ADD CONSTRAINT staged_content_versions_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: student_grades student_grades_cohort_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_grades
    ADD CONSTRAINT student_grades_cohort_id_fkey FOREIGN KEY (cohort_id) REFERENCES public.cohorts(id) ON DELETE SET NULL;


--
-- Name: student_grades student_grades_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_grades
    ADD CONSTRAINT student_grades_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: student_grades student_grades_graded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_grades
    ADD CONSTRAINT student_grades_graded_by_fkey FOREIGN KEY (graded_by) REFERENCES auth.users(id) ON DELETE SET NULL;


--
-- Name: student_grades student_grades_student_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.student_grades
    ADD CONSTRAINT student_grades_student_id_fkey FOREIGN KEY (student_id) REFERENCES auth.users(id) ON DELETE CASCADE;


--
-- Name: submission_declarations submission_declarations_submission_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.submission_declarations
    ADD CONSTRAINT submission_declarations_submission_id_fkey FOREIGN KEY (submission_id) REFERENCES public.assignment_submissions(id) ON DELETE CASCADE;


--
-- Name: translation_jobs translation_jobs_course_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.translation_jobs
    ADD CONSTRAINT translation_jobs_course_id_fkey FOREIGN KEY (course_id) REFERENCES public.courses(id) ON DELETE CASCADE;


--
-- Name: translation_jobs translation_jobs_requested_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.translation_jobs
    ADD CONSTRAINT translation_jobs_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.profiles(id) ON DELETE SET NULL;


--
-- Name: announcements; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.announcements ENABLE ROW LEVEL SECURITY;

--
-- Name: assignment_rubrics; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.assignment_rubrics ENABLE ROW LEVEL SECURITY;

--
-- Name: assignment_submissions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.assignment_submissions ENABLE ROW LEVEL SECURITY;

--
-- Name: assignments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.assignments ENABLE ROW LEVEL SECURITY;

--
-- Name: audit_logs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY;

--
-- Name: audit_logs audit_logs_select_admin; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY audit_logs_select_admin ON public.audit_logs FOR SELECT TO authenticated USING (( SELECT public.is_platform_staff() AS is_platform_staff));


--
-- Name: certificates; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.certificates ENABLE ROW LEVEL SECURITY;

--
-- Name: certificates certificates_select_own_or_reviewer; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY certificates_select_own_or_reviewer ON public.certificates FOR SELECT TO authenticated USING (((user_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff() OR public.is_staff_of(organization_id)));


--
-- Name: chapter_blocks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.chapter_blocks ENABLE ROW LEVEL SECURITY;

--
-- Name: chapter_notes; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.chapter_notes ENABLE ROW LEVEL SECURITY;


--
-- Name: chapter_progress; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.chapter_progress ENABLE ROW LEVEL SECURITY;

--
-- Name: chapter_progress chapter_progress_select; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY chapter_progress_select ON public.chapter_progress FOR SELECT TO authenticated USING (((user_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff()));


--
-- Name: chapters; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.chapters ENABLE ROW LEVEL SECURITY;

--
-- Name: cohort_courses; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.cohort_courses ENABLE ROW LEVEL SECURITY;

--
-- Name: cohorts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.cohorts ENABLE ROW LEVEL SECURITY;

--
-- Name: cohorts cohorts_select_own_organization; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY cohorts_select_own_organization ON public.cohorts FOR SELECT TO authenticated USING ((public.is_platform_staff() OR public.is_staff_of(organization_id)));


--
-- Name: content_versions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.content_versions ENABLE ROW LEVEL SECURITY;

--
-- Name: content_versions content_versions_service_role_all; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY content_versions_service_role_all ON public.content_versions TO service_role USING (true) WITH CHECK (true);


--
-- Name: course_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.course_events ENABLE ROW LEVEL SECURITY;

--
-- Name: course_events course_events_select; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY course_events_select ON public.course_events FOR SELECT TO authenticated USING (((created_by = ( SELECT auth.uid() AS uid)) OR (EXISTS ( SELECT 1
   FROM public.enrollments e
  WHERE (((e.course_id)::text = (course_events.course_id)::text) AND (e.user_id = ( SELECT auth.uid() AS uid))))) OR ( SELECT public.is_platform_staff() AS is_platform_staff)));


--
-- Name: course_prerequisites; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.course_prerequisites ENABLE ROW LEVEL SECURITY;

--
-- Name: course_reviews; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.course_reviews ENABLE ROW LEVEL SECURITY;

--
-- Name: courses; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.courses ENABLE ROW LEVEL SECURITY;

--
-- Name: courses courses_select_published; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY courses_select_published ON public.courses FOR SELECT TO authenticated USING (((created_by = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff() OR ((status = 'published'::text) AND ((access_mode = 'public'::text) OR public.is_member_of(organization_id)))));


--
-- Name: daily_challenge_attempts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.daily_challenge_attempts ENABLE ROW LEVEL SECURITY;

--
-- Name: daily_challenge_options; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.daily_challenge_options ENABLE ROW LEVEL SECURITY;

--
-- Name: daily_challenge_question_events; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.daily_challenge_question_events ENABLE ROW LEVEL SECURITY;

--
-- Name: daily_challenge_questions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.daily_challenge_questions ENABLE ROW LEVEL SECURITY;

--
-- Name: daily_challenge_schedule; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.daily_challenge_schedule ENABLE ROW LEVEL SECURITY;

--
-- Name: daily_challenge_streaks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.daily_challenge_streaks ENABLE ROW LEVEL SECURITY;

--
-- Name: daily_challenge_attempts dc_attempts_select_own; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY dc_attempts_select_own ON public.daily_challenge_attempts FOR SELECT TO authenticated USING ((user_id = ( SELECT auth.uid() AS uid)));


--
-- Name: daily_challenge_options dc_options_select_via_question; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY dc_options_select_via_question ON public.daily_challenge_options FOR SELECT TO authenticated USING ((EXISTS ( SELECT 1
   FROM public.daily_challenge_questions q
  WHERE ((q.id = daily_challenge_options.question_id) AND (((q.status = 'published'::text) AND (q.rejected = false) AND (EXISTS ( SELECT 1
           FROM public.daily_challenge_schedule s
          WHERE ((s.question_id = q.id) AND (s.challenge_date <= ((now() AT TIME ZONE 'UTC'::text))::date))))) OR public.is_platform_staff())))));


--
-- Name: daily_challenge_question_events dc_q_events_select_editorial; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY dc_q_events_select_editorial ON public.daily_challenge_question_events FOR SELECT TO authenticated USING (public.is_platform_staff());


--
-- Name: daily_challenge_questions dc_questions_select; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY dc_questions_select ON public.daily_challenge_questions FOR SELECT TO authenticated USING ((public.is_platform_staff() OR ((status = 'published'::text) AND (rejected = false) AND (EXISTS ( SELECT 1
   FROM public.daily_challenge_schedule s
  WHERE ((s.question_id = daily_challenge_questions.id) AND (s.challenge_date <= ((now() AT TIME ZONE 'UTC'::text))::date)))))));


--
-- Name: daily_challenge_schedule dc_schedule_select_visible; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY dc_schedule_select_visible ON public.daily_challenge_schedule FOR SELECT TO authenticated USING (((challenge_date <= ((now() AT TIME ZONE 'UTC'::text))::date) OR public.is_platform_staff()));


--
-- Name: daily_challenge_streaks dc_streaks_select_own; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY dc_streaks_select_own ON public.daily_challenge_streaks FOR SELECT TO authenticated USING ((user_id = ( SELECT auth.uid() AS uid)));


--
-- Name: dmca_complaints; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.dmca_complaints ENABLE ROW LEVEL SECURITY;

--
-- Name: enrollments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.enrollments ENABLE ROW LEVEL SECURITY;

--
-- Name: enrollments enrollments_select; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY enrollments_select ON public.enrollments FOR SELECT TO authenticated USING (((user_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff()));


--
-- Name: grade_exemptions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.grade_exemptions ENABLE ROW LEVEL SECURITY;

--
-- Name: grade_sheet_rows; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.grade_sheet_rows ENABLE ROW LEVEL SECURITY;

--
-- Name: grade_sheets; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.grade_sheets ENABLE ROW LEVEL SECURITY;

--
-- Name: invitations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.invitations ENABLE ROW LEVEL SECURITY;

--
-- Name: legal_acceptances; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.legal_acceptances ENABLE ROW LEVEL SECURITY;

--
-- Name: legal_notices_seen; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.legal_notices_seen ENABLE ROW LEVEL SECURITY;

--
-- Name: modules; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.modules ENABLE ROW LEVEL SECURITY;

--
-- Name: notifications; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.notifications ENABLE ROW LEVEL SECURITY;

--
-- Name: notifications notifications_select_own; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY notifications_select_own ON public.notifications FOR SELECT TO authenticated USING ((user_id = ( SELECT auth.uid() AS uid)));


--
-- Name: org_settings; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.org_settings ENABLE ROW LEVEL SECURITY;

--
-- Name: organization_members; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.organization_members ENABLE ROW LEVEL SECURITY;

--
-- Name: organization_members organization_members_select_self; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY organization_members_select_self ON public.organization_members FOR SELECT TO authenticated USING ((user_id = ( SELECT auth.uid() AS uid)));


--
-- Name: organizations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.organizations ENABLE ROW LEVEL SECURITY;

--
-- Name: profiles; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;

--
-- Name: profiles profiles_select_self; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY profiles_select_self ON public.profiles FOR SELECT TO authenticated USING ((id = ( SELECT auth.uid() AS uid)));


--
-- Name: profiles profiles_service_role_full; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY profiles_service_role_full ON public.profiles TO service_role USING (true) WITH CHECK (true);


--
-- Name: profiles profiles_update_own_safe_fields; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY profiles_update_own_safe_fields ON public.profiles FOR UPDATE TO authenticated USING ((( SELECT auth.uid() AS uid) = id)) WITH CHECK ((( SELECT auth.uid() AS uid) = id));


--
-- Name: POLICY profiles_update_own_safe_fields ON profiles; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON POLICY profiles_update_own_safe_fields ON public.profiles IS 'Self-update is gated on row ownership. Column-level immutability (id / role / email / created_at / organization_id / deactivated_at / deleted_at / onboarding_completed_at / phone / calendar_ical_min_iat), the shape of a new avatar_url (an upload in the avatars bucket under the account''s own folder), and the rule that a deactivated account edits nothing, are enforced by trg_profiles_protect_immutable_fields, which only fires for the authenticated role so service-mediated writes (FastAPI postgres connection, service_role JWT) can still legitimately change those columns. The safe fields that remain are full_name, avatar_url, preferred_locale, locale_source, time_zone, time_zone_source, birth_date, country_code, region, city, church and email_off.';


--
-- Name: quiz_answers; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.quiz_answers ENABLE ROW LEVEL SECURITY;

--
-- Name: quiz_answers quiz_answers_select_own; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY quiz_answers_select_own ON public.quiz_answers FOR SELECT TO authenticated USING (((EXISTS ( SELECT 1
   FROM public.quiz_attempts qa
  WHERE ((qa.id = quiz_answers.attempt_id) AND (qa.user_id = ( SELECT auth.uid() AS uid))))) OR public.is_platform_staff()));


--
-- Name: quiz_attempts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.quiz_attempts ENABLE ROW LEVEL SECURITY;

--
-- Name: quiz_attempts quiz_attempts_select_own; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY quiz_attempts_select_own ON public.quiz_attempts FOR SELECT TO authenticated USING (((user_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff()));


--
-- Name: quiz_extra_attempts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.quiz_extra_attempts ENABLE ROW LEVEL SECURITY;

--
-- Name: quiz_extra_attempts quiz_extra_attempts_select_own; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY quiz_extra_attempts_select_own ON public.quiz_extra_attempts FOR SELECT TO authenticated USING (((user_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff()));


--
-- Name: quiz_options; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.quiz_options ENABLE ROW LEVEL SECURITY;

--
-- Name: quiz_questions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.quiz_questions ENABLE ROW LEVEL SECURITY;

--
-- Name: quizzes; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.quizzes ENABLE ROW LEVEL SECURITY;

--
-- Name: rubric_criteria; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.rubric_criteria ENABLE ROW LEVEL SECURITY;

--
-- Name: rubric_levels; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.rubric_levels ENABLE ROW LEVEL SECURITY;

--
-- Name: rubric_marks; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.rubric_marks ENABLE ROW LEVEL SECURITY;

--
-- Name: rubrics; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.rubrics ENABLE ROW LEVEL SECURITY;

--
-- Name: staged_content_versions; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.staged_content_versions ENABLE ROW LEVEL SECURITY;

--
-- Name: student_grades; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.student_grades ENABLE ROW LEVEL SECURITY;

--
-- Name: student_grades student_grades_select; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY student_grades_select ON public.student_grades FOR SELECT TO authenticated USING (((student_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff()));


--
-- Name: submission_declarations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.submission_declarations ENABLE ROW LEVEL SECURITY;

--
-- Name: assignment_submissions submissions_select_own_or_teacher; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY submissions_select_own_or_teacher ON public.assignment_submissions FOR SELECT TO authenticated USING (((student_id = ( SELECT auth.uid() AS uid)) OR public.is_platform_staff()));


--
-- Name: translation_jobs; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.translation_jobs ENABLE ROW LEVEL SECURITY;

--
-- Name: worker_leases; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.worker_leases ENABLE ROW LEVEL SECURITY;

--
-- Name: translation_jobs translation_jobs_no_client_access; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY translation_jobs_no_client_access ON public.translation_jobs TO anon, authenticated USING (false) WITH CHECK (false);


--
-- PostgreSQL database dump complete
--

\unrestrict LDUTi2G0ih5drfwFdeLhUDWNuRHQZ2KlXO94CEEZZmRO2D1c5eob6hYiossbIij

