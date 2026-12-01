-- Motivo de cierre y niveles SL/TP de cada operacion cerrada.
--
-- Para el analisis mensual de por que los EAs ganan o pierden (ZIP de ea_monitor): hasta ahora el motivo
-- del cierre solo se deducia del comentario ("[sl ...]", "[tp ...]"), que MT5 no siempre escribe.
--   close_reason : 'SL' | 'TP' | 'EA' (cerrada por un experto: la logica del propio EA: salida por tiempo, senal,
--                  trailing..., el News Manager u otro EA) | 'MANUAL' | 'STOPOUT' | 'OTRO' (v1.16: DEAL_REASON de MT5)
--                  NULL = desconocido. Las importadas de HTML se rellenan comparando el precio de cierre con
--                  el SL/TP (reimportar_cierre_y_niveles.py); las del reportero, de la v1.16 en adelante.
--   sl, tp       : nivel de Stop Loss / Take Profit de la operacion. En las importadas de HTML es el nivel
--                  que tenia AL CERRAR (con trailing puede no ser el inicial); desde la v1.16 el del reportero
--                  es el inicial. 0 / NULL = sin nivel.
--
-- Ejecutar UNA vez en el SQL Editor de Supabase. Es seguro repetirlo (if not exists) y no cambia ninguna fila.
alter table closed_trades
  add column if not exists close_reason text,
  add column if not exists sl double precision,
  add column if not exists tp double precision;
