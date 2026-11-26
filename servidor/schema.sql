-- Instalacion inicial. Cambios de estructura solo mediante SQL manual autorizado.
CREATE TABLE IF NOT EXISTS public.users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE CHECK (email <> '' AND email = lower(btrim(email))),
    password_hash TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    telegram_username TEXT
);

CREATE TABLE IF NOT EXISTS public.trusted_contacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    name TEXT NOT NULL,
    telegram_chat_id BIGINT NOT NULL CHECK (telegram_chat_id <> 0),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (user_id, telegram_chat_id)
);

CREATE TABLE IF NOT EXISTS public.fall_episodes (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    criterion TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('CONFIRMADO', 'RECUPERADO', 'FINALIZADO')),
    started_at TIMESTAMPTZ NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL,
    recovered_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    floor_seconds DOUBLE PRECISION NOT NULL DEFAULT 0
        CHECK (floor_seconds >= 0 AND floor_seconds < 'Infinity'::float8)
);
CREATE INDEX IF NOT EXISTS ix_fall_episodes_user_started ON public.fall_episodes (user_id, started_at DESC);

CREATE TABLE IF NOT EXISTS public.notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    episode_id UUID NOT NULL REFERENCES public.fall_episodes(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    contact_id UUID NOT NULL REFERENCES public.trusted_contacts(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    telegram_chat_id BIGINT NOT NULL,
    kind TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (state IN ('PENDING', 'SENDING', 'RETRY', 'SENT', 'FAILED', 'UNKNOWN', 'CANCELLED')),
    attempts SMALLINT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_error TEXT,
    UNIQUE (episode_id, telegram_chat_id, kind)
);
CREATE INDEX IF NOT EXISTS ix_notifications_contact ON public.notifications (contact_id);
