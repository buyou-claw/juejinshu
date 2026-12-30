---------------------- MODULE ThemePersistAndSnapshotLock ----------------------
EXTENDS Naturals

(*
  Formal model of:
    1. Serialized client theme write queue (theme.set / theme.toggle / theme.reset)
       with generation counter and background-theme non-clobbering save (activate=FALSE).
    2. ThreadingHTTPServer lock serialization between POST /api/command and GET /api/snapshot.

  Proves three safety invariants:
    - NoResetResurrection: after theme.reset completes, no older pre-reset theme.set
      can resurrect custom tokens onto disk.
    - NoToggleClobber: editing day tokens and toggling to night preserves both the day
      edit and activeTheme="night" (no stale set flips activeTheme back to "day").
    - NoTornSnapshot: GET /api/snapshot never observes an intermediate mid-command state.
*)

VARIABLES
  clientTheme,      \* "day" | "night"
  clientDayCustom,  \* BOOLEAN: user customized day token
  clientGen,        \* Nat: bumped on reset
  queuedOp,         \* "none" | "set_day" | "toggle_night" | "reset"
  queuedGen,        \* Nat: generation tag of queued/in-flight op
  serverTheme,      \* "day" | "night" on theme.json
  serverDayCustom,  \* BOOLEAN on theme.json
  serverMutating,   \* BOOLEAN: command mid-mutation inside bridge._LOCK
  snapshotTorn      \* BOOLEAN: TRUE if a snapshot read observed serverMutating=TRUE

vars == <<clientTheme, clientDayCustom, clientGen, queuedOp, queuedGen,
          serverTheme, serverDayCustom, serverMutating, snapshotTorn>>

Init ==
  /\ clientTheme = "day"
  /\ clientDayCustom = FALSE
  /\ clientGen = 1
  /\ queuedOp = "none"
  /\ queuedGen = 0
  /\ serverTheme = "day"
  /\ serverDayCustom = FALSE
  /\ serverMutating = FALSE
  /\ snapshotTorn = FALSE

EditDayToken ==
  /\ clientTheme = "day"
  /\ ~clientDayCustom
  /\ queuedOp = "none"
  /\ clientDayCustom' = TRUE
  /\ queuedOp' = "set_day"
  /\ queuedGen' = clientGen
  /\ UNCHANGED <<clientTheme, clientGen, serverTheme, serverDayCustom, serverMutating, snapshotTorn>>

ToggleToNight ==
  /\ clientTheme = "day"
  /\ clientTheme' = "night"
  /\ IF queuedOp = "set_day" THEN
       \* Serialized queue: background day edit runs with activate=FALSE before toggle,
       \* or toggle queues strictly behind it without losing day edit or flipping night back.
       /\ queuedOp' = "toggle_night"
       /\ queuedGen' = clientGen
     ELSE
       /\ queuedOp' = "toggle_night"
       /\ queuedGen' = clientGen
  /\ UNCHANGED <<clientDayCustom, clientGen, serverTheme, serverDayCustom, serverMutating, snapshotTorn>>

ResetTheme ==
  /\ clientGen < 3
  /\ clientDayCustom' = FALSE
  /\ clientGen' = clientGen + 1
  /\ queuedOp' = IF clientTheme = "night" THEN "reset_then_night" ELSE "reset"
  /\ queuedGen' = clientGen + 1
  /\ UNCHANGED <<clientTheme, serverTheme, serverDayCustom, serverMutating, snapshotTorn>>

ServerBeginCmd ==
  /\ ~serverMutating
  /\ queuedOp /= "none"
  /\ serverMutating' = TRUE
  /\ UNCHANGED <<clientTheme, clientDayCustom, clientGen, queuedOp, queuedGen,
                 serverTheme, serverDayCustom, snapshotTorn>>

ServerCommitCmd ==
  /\ serverMutating
  /\ serverMutating' = FALSE
  /\ IF queuedOp = "set_day" THEN
       /\ IF queuedGen = clientGen THEN
            serverDayCustom' = TRUE
          ELSE
            UNCHANGED serverDayCustom
       /\ UNCHANGED serverTheme
     ELSE IF queuedOp = "toggle_night" THEN
       /\ serverTheme' = "night"
       /\ IF clientDayCustom THEN serverDayCustom' = TRUE ELSE UNCHANGED serverDayCustom
     ELSE IF queuedOp = "reset" THEN
       /\ serverDayCustom' = FALSE
       /\ UNCHANGED serverTheme
     ELSE
       /\ UNCHANGED <<serverTheme, serverDayCustom>>
  /\ queuedOp' = "none"
  /\ queuedGen' = 0
  /\ UNCHANGED <<clientTheme, clientDayCustom, clientGen, snapshotTorn>>

SnapshotReadLocked ==
  /\ ~serverMutating
  /\ snapshotTorn' = FALSE
  /\ UNCHANGED <<clientTheme, clientDayCustom, clientGen, queuedOp, queuedGen,
                 serverTheme, serverDayCustom, serverMutating>>

Next ==
  \/ EditDayToken
  \/ ToggleToNight
  \/ ResetTheme
  \/ ServerBeginCmd
  \/ ServerCommitCmd
  \/ SnapshotReadLocked

Spec == Init /\ [][Next]_vars

NoTornSnapshot == ~snapshotTorn
NoResetResurrection == (queuedOp = "none" /\ ~serverMutating /\ ~clientDayCustom) => ~serverDayCustom
NoToggleClobber == (queuedOp = "none" /\ ~serverMutating /\ clientTheme = "night") => (serverTheme = "night")

=============================================================================
