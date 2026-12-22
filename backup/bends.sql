-- Dobleces elegidos por el cliente (feature "bends").
--
-- El frente elige un ángulo por doblez, el backend lo cobra y lo guarda con el
-- pago; el deal del CRM se crea después, cuando Wompi confirma por webhook, y
-- para entonces los ángulos solo pueden venir de la base de datos.
--
-- Ejecutar ANTES de desplegar el backend con esta función:
--   psql "postgres://usuario:clave@host:puerto/bd" -f backup/bends.sql
--
-- Es idempotente: se puede volver a ejecutar sin duplicar nada.

BEGIN;

-- ---------------------------------------------------------------- tabla

CREATE TABLE IF NOT EXISTS "PAYMENT"."TB_PAYMENT_BENDS" (
    "bendId" integer NOT NULL,
    "mtPayment" integer NOT NULL,
    "part" integer NOT NULL,
    "bendLineIndex" integer NOT NULL,
    "occurrence" integer NOT NULL,
    angle double precision NOT NULL,
    "length" double precision
);

CREATE SEQUENCE IF NOT EXISTS "PAYMENT"."TB_PAYMENT_BENDS_bendId_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE "PAYMENT"."TB_PAYMENT_BENDS_bendId_seq"
    OWNED BY "PAYMENT"."TB_PAYMENT_BENDS"."bendId";

ALTER TABLE ONLY "PAYMENT"."TB_PAYMENT_BENDS"
    ALTER COLUMN "bendId"
    SET DEFAULT nextval('"PAYMENT"."TB_PAYMENT_BENDS_bendId_seq"'::regclass);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'TB_PAYMENT_BENDS_pkey'
    ) THEN
        ALTER TABLE ONLY "PAYMENT"."TB_PAYMENT_BENDS"
            ADD CONSTRAINT "TB_PAYMENT_BENDS_pkey" PRIMARY KEY ("bendId");
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'TB_PAYMENT_BENDS_mtPayment_fkey'
    ) THEN
        ALTER TABLE ONLY "PAYMENT"."TB_PAYMENT_BENDS"
            ADD CONSTRAINT "TB_PAYMENT_BENDS_mtPayment_fkey"
            FOREIGN KEY ("mtPayment")
            REFERENCES "PAYMENT"."TB_PAYMENT_MTPAYMENT"("mtPayment")
            ON DELETE CASCADE;
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS "TB_PAYMENT_BENDS_mtPayment_idx"
    ON "PAYMENT"."TB_PAYMENT_BENDS" ("mtPayment");

COMMENT ON TABLE "PAYMENT"."TB_PAYMENT_BENDS" IS
    'Angulo de cada doblez pedido, por item de pago (mtPayment). part/bendLineIndex/occurrence son la identidad del nodo del GLB.';

-- ------------------------------------------- guardar los dobleces del item

CREATE OR REPLACE PROCEDURE "PAYMENT"."SP_PA_PAYMENTPKG_AGREGARIMTPAYMENT"(IN p_datatype text)
    LANGUAGE plpgsql
    AS $$
DECLARE
    V_DATAJSON JSON;
    V_MTID "PAYMENT"."TB_PAYMENT_MTPAYMENT"."mtId"%TYPE;
    V_PAYMENTID "PAYMENT"."TB_PAYMENT_MTPAYMENT"."paymentId"%TYPE;
    V_AMOUNT "PAYMENT"."TB_PAYMENT_MTPAYMENT"."amount"%TYPE;
    V_FILE "PAYMENT"."TB_PAYMENT_MTPAYMENT"."file"%TYPE;
    V_BENDS JSON;
    V_BEND JSON;
    p_id integer;
BEGIN
    p_id := nextval('"PAYMENT"."TB_PAYMENT_MTPAYMENT_mtPayment_seq"');
    V_DATAJSON := p_datatype::json;
    V_MTID      := (V_DATAJSON->>'mtId')::integer;
    V_PAYMENTID := (V_DATAJSON->>'paymentId')::integer;
    V_AMOUNT := (V_DATAJSON->>'amount')::integer;
	V_FILE := (V_DATAJSON->>'fileId')::integer;
    INSERT INTO "PAYMENT"."TB_PAYMENT_MTPAYMENT"
        ("mtPayment", "mtId", "paymentId", "amount", "file")
    VALUES
        (
            p_id,
            V_MTID,
            V_PAYMENTID,
            V_AMOUNT,
			V_FILE
        );

    -- Los dobleces que el cliente pidió para este archivo. Un item sin
    -- dobleces (o un pago anterior a esta función) simplemente no trae filas.
    V_BENDS := COALESCE(V_DATAJSON->'bends', '[]'::json);
    FOR V_BEND IN SELECT * FROM json_array_elements(V_BENDS) LOOP
        INSERT INTO "PAYMENT"."TB_PAYMENT_BENDS"
            ("mtPayment", "part", "bendLineIndex", "occurrence", angle, "length")
        VALUES
            (
                p_id,
                COALESCE((V_BEND->>'part')::integer, 0),
                COALESCE((V_BEND->>'bendLineIndex')::integer, 0),
                COALESCE((V_BEND->>'occurrence')::integer, 0),
                (V_BEND->>'angle')::double precision,
                (V_BEND->>'length')::double precision
            );
    END LOOP;
END;
$$;

-- --------------------------------------------- pasar los dobleces al item

CREATE OR REPLACE PROCEDURE "PAYMENT"."SP_PA_PAYMENTPKG_AGREGARPAYMENT"(IN p_datatype text, OUT p_id numeric)
    LANGUAGE plpgsql
    AS $$
DECLARE
    V_DATAJSON JSON;
    V_P_ID "PAYMENT"."TB_PAYMENT_PAYMENTS"."p_id"%TYPE;
    V_STATUS "PAYMENT"."TB_PAYMENT_PAYMENTS".status%TYPE;
    V_REFERENCE "PAYMENT"."TB_PAYMENT_PAYMENTS"."reference"%TYPE;
    V_PAYMENTMETHODID "PAYMENT"."TB_PAYMENT_PAYMENTS"."paymentMethodId"%TYPE;
    V_ITEMS JSON;
    elem JSON;
    V_MTID INTEGER;
    V_COSTID "PAYMENT"."TB_PAYMENT_PAYMENTS"."costId"%TYPE;
BEGIN
    p_id := nextval('"PAYMENT"."TB_PAYMENT_PAYMENTS_paymentId_seq"');
    V_DATAJSON := p_datatype::json;

    V_P_ID             := V_DATAJSON->>'p_id';
    V_STATUS           := V_DATAJSON->>'status';
    V_REFERENCE        := V_DATAJSON->>'reference';
    V_PAYMENTMETHODID  := (V_DATAJSON->>'paymentMethodId')::integer;

	INSERT INTO "PAYMENT"."TB_PAYMENT_PAYMENTS"
        (
            "paymentId",
            "p_id",
            "status",
            "reference",
            "createdAt",
            "paymentMethodId",
			"costId"
        )
    VALUES
        (
            p_id,
            V_P_ID,
            V_STATUS,
            V_REFERENCE,
            NOW(),
            V_PAYMENTMETHODID,
			"PAYMENT"."FU_PA_PAYMENTPKG_GETLASTCOSTID"()
		);
    V_ITEMS := V_DATAJSON->'items';
    FOR elem IN SELECT * FROM json_array_elements(V_ITEMS) LOOP
		V_MTID := "MATERIAL"."FU_MA_MATERIALPKG_GETMTBYUSERIDMATERIALIDTHICKNESSID"(
	        (elem->>'materialId')::integer,
	        (elem->>'thicknessId')::integer
	    );
        -- json_build_object en vez de concatenar texto: los dobleces son un
        -- arreglo y concatenarlo a mano rompía el JSON.
        CALL "PAYMENT"."SP_PA_PAYMENTPKG_AGREGARIMTPAYMENT"(
            json_build_object(
                'mtId', V_MTID,
                'paymentId', p_id,
                'amount', (elem->>'amount')::integer,
                'fileId', (elem->>'fileId')::integer,
                'bends', COALESCE(elem->'bends', '[]'::json)
            )::text
    	);
    END LOOP;
END;
$$;

-- ------------------------- devolver los dobleces con la información del pago

CREATE OR REPLACE FUNCTION "PAYMENT"."FU_PA_PAYMENTPKG_GETPAYMENTINFOBYREFERENCE"(p_reference text) RETURNS json
    LANGUAGE plpgsql
    AS $$
DECLARE
    userJson json;
    paymentJson json;
BEGIN
    SELECT json_agg(row_to_json(t)) INTO userJson
    FROM (
        SELECT
            utuu."userId" as "id",
            utuu."names",
            utuu."lastNames",
            utuu."email",
            utuu."address",
            utuu."phone",
            utuu."identification"
        FROM "USER"."TB_USU_USERS" utuu
        LEFT JOIN "FILE"."TB_FILE_FILES" ftff ON ftff."userId" = utuu."userId"
        LEFT JOIN "PAYMENT"."TB_PAYMENT_MTPAYMENT" ptpmp ON ptpmp."file" = ftff."fileId"
        LEFT JOIN "PAYMENT"."TB_PAYMENT_PAYMENTS" ptpp ON ptpp."paymentId" = ptpmp."paymentId"
        WHERE ptpp."reference" = p_reference
        GROUP BY utuu."userId", utuu."names", utuu."lastNames", utuu."email", utuu."address", utuu."phone", utuu."identification"
    ) t;

    SELECT json_agg(row_to_json(t)) INTO paymentJson
    FROM (
        SELECT
            ftff."fileId",
            ftff."name",
            mtmm."materialId",
            mtmm."name" as "materialName",
            mtmt."thicknessId",
            mtmt."name" as "thicknessName",
            ptpmp."amount",
            COALESCE((
                SELECT json_agg(
                    json_build_object(
                        'part', b."part",
                        'bendLineIndex', b."bendLineIndex",
                        'occurrence', b."occurrence",
                        'angle', b.angle,
                        'length', b."length"
                    ) ORDER BY b."bendId"
                )
                FROM "PAYMENT"."TB_PAYMENT_BENDS" b
                WHERE b."mtPayment" = ptpmp."mtPayment"
            ), '[]'::json) as "bends"
        FROM "PAYMENT"."TB_PAYMENT_MTPAYMENT" ptpmp
        LEFT JOIN "PAYMENT"."TB_PAYMENT_PAYMENTS" ptpp ON ptpp."paymentId" = ptpmp."paymentId"
        LEFT JOIN "FILE"."TB_FILE_FILES" ftff ON ftff."fileId" = ptpmp."file"
        LEFT JOIN "MATERIAL"."TB_MATERIAL_MATERIALTHICKNESS" mtmmt ON mtmmt."mtId" = ptpmp."mtId"
        LEFT JOIN "MATERIAL"."TB_MATERIAL_MATERIALS" mtmm ON mtmm."materialId" = mtmmt."materialId"
        LEFT JOIN "MATERIAL"."TB_MATERIAL_THICKNESS" mtmt ON mtmt."thicknessId" = mtmmt."thicknessId"
        WHERE ptpp."reference" = p_reference
    ) t;

    RETURN json_build_object(
        'user', COALESCE(userJson, '[]'::json),
        'items', COALESCE(paymentJson, '[]'::json)
    );
END;
$$;

COMMIT;

-- Verificación (con una referencia real):
--   SELECT "PAYMENT"."FU_PA_PAYMENTPKG_GETPAYMENTINFOBYREFERENCE"('referencia');
--   SELECT * FROM "PAYMENT"."TB_PAYMENT_BENDS" ORDER BY "bendId" DESC LIMIT 20;
