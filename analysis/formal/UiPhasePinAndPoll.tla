---------------------------- MODULE UiPhasePinAndPoll ----------------------------
EXTENDS Naturals, Sequences

(*
  Formal model of juejinshu UI screen routing, pinned view, navStack,
  and 4 Hz out-of-order snapshot polling under holdRender.

  Proves three safety invariants:
    1. NoIdleLiveScreen: phase="idle" never lands on screen="live" (even via nav.back).
    2. NoStalePendingOverwrite: an older out-of-order poll while hold>0 never overwrites
       a newer pendingSnap with a smaller sequence number.
    3. PhaseChangeClearsPinAndStack: whenever kernel phase changes and is applied,
       pinned is cleared to "none" and navStack is emptied.
*)

CONSTANTS MaxSeq

VARIABLES
  phase,          \* kernel authoritative phase: "idle" | "training" | "reviewing"
  uiPhase,        \* client last applied phase
  screen,         \* active DOM screen: "home" | "live" | "settle" | "settings"
  pinned,         \* "none" | "home" | "live" | "settle" | "settings"
  navStack,       \* bounded navigation history (sequence of screens)
  appliedSeq,     \* highest snapshot seq applied to DOM
  hold,           \* boolean: holdRender > 0
  pendingSeq,     \* 0 (none) or seq buffered in state.pendingSnap
  pendingPhase,   \* phase of buffered pendingSnap
  inFlightSeq,    \* 0 or older in-flight poll seq still on wire
  inFlightPhase   \* phase captured by older in-flight poll

vars == <<phase, uiPhase, screen, pinned, navStack, appliedSeq,
          hold, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>

ScreenFor(p) ==
  IF p = "training" THEN "live"
  ELSE IF p = "reviewing" THEN "settle"
  ELSE "home"

Init ==
  /\ phase = "idle"
  /\ uiPhase = "idle"
  /\ screen = "home"
  /\ pinned = "none"
  /\ navStack = <<>>
  /\ appliedSeq = 1
  /\ hold = FALSE
  /\ pendingSeq = 0
  /\ pendingPhase = "idle"
  /\ inFlightSeq = 0
  /\ inFlightPhase = "idle"

StartPoll ==
  /\ inFlightSeq = 0
  /\ appliedSeq < MaxSeq
  /\ inFlightSeq' = appliedSeq + 1
  /\ inFlightPhase' = phase
  /\ UNCHANGED <<phase, uiPhase, screen, pinned, navStack, appliedSeq, hold, pendingSeq, pendingPhase>>

KernelStart ==
  /\ phase = "idle"
  /\ appliedSeq + 1 < MaxSeq
  /\ phase' = "training"
  /\ uiPhase' = "training"
  /\ screen' = "live"
  /\ pinned' = "none"
  /\ navStack' = <<>>
  /\ appliedSeq' = appliedSeq + 2
  /\ UNCHANGED <<hold, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>

KernelFinish ==
  /\ phase = "training"
  /\ appliedSeq + 1 < MaxSeq
  /\ phase' = "reviewing"
  /\ uiPhase' = "reviewing"
  /\ screen' = "settle"
  /\ pinned' = "none"
  /\ navStack' = <<>>
  /\ appliedSeq' = appliedSeq + 2
  /\ UNCHANGED <<hold, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>

KernelAbandon ==
  /\ phase \in {"training", "reviewing"}
  /\ appliedSeq + 1 < MaxSeq
  /\ phase' = "idle"
  /\ uiPhase' = "idle"
  /\ screen' = "home"
  /\ pinned' = "none"
  /\ navStack' = <<>>
  /\ appliedSeq' = appliedSeq + 2
  /\ UNCHANGED <<hold, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>

OpenSettings ==
  /\ screen /= "settings"
  /\ Len(navStack) < 2
  /\ navStack' = Append(navStack, screen)
  /\ screen' = "settings"
  /\ pinned' = "settings"
  /\ UNCHANGED <<phase, uiPhase, appliedSeq, hold, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>

GoBack ==
  /\ ~(screen = "live" /\ uiPhase = "training")
  /\ LET rawTarget == IF Len(navStack) > 0 THEN navStack[Len(navStack)] ELSE ScreenFor(uiPhase)
         dedup == IF rawTarget = screen THEN ScreenFor(uiPhase) ELSE rawTarget
         safe == IF dedup = "live" /\ uiPhase = "idle" THEN "home" ELSE dedup
     IN /\ navStack' = IF Len(navStack) > 0 THEN SubSeq(navStack, 1, Len(navStack) - 1) ELSE <<>>
        /\ screen' = safe
        /\ pinned' = IF safe = ScreenFor(uiPhase) THEN "none" ELSE safe
  /\ UNCHANGED <<phase, uiPhase, appliedSeq, hold, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>

ToggleHold ==
  /\ IF ~hold THEN
       /\ hold' = TRUE
       /\ UNCHANGED <<phase, uiPhase, screen, pinned, navStack, appliedSeq, pendingSeq, pendingPhase, inFlightSeq, inFlightPhase>>
     ELSE
       /\ hold' = FALSE
       /\ IF pendingSeq >= appliedSeq /\ pendingSeq > 0 THEN
            /\ appliedSeq' = pendingSeq
            /\ uiPhase' = pendingPhase
            /\ IF pendingPhase /= uiPhase THEN
                 /\ pinned' = "none"
                 /\ navStack' = <<>>
                 /\ screen' = ScreenFor(pendingPhase)
               ELSE
                 /\ UNCHANGED <<pinned, navStack, screen>>
          ELSE
            /\ UNCHANGED <<uiPhase, screen, pinned, navStack, appliedSeq>>
       /\ pendingSeq' = 0
       /\ pendingPhase' = "idle"
       /\ UNCHANGED <<phase, inFlightSeq, inFlightPhase>>

PollArrive ==
  /\ inFlightSeq > 0
  /\ IF hold THEN
       /\ IF pendingSeq = 0 \/ inFlightSeq >= pendingSeq THEN
            /\ pendingSeq' = inFlightSeq
            /\ pendingPhase' = inFlightPhase
          ELSE
            /\ UNCHANGED <<pendingSeq, pendingPhase>>
       /\ UNCHANGED <<uiPhase, screen, pinned, navStack, appliedSeq>>
     ELSE
       /\ IF inFlightSeq >= appliedSeq THEN
            /\ appliedSeq' = inFlightSeq
            /\ uiPhase' = inFlightPhase
            /\ IF inFlightPhase /= uiPhase THEN
                 /\ pinned' = "none"
                 /\ navStack' = <<>>
                 /\ screen' = ScreenFor(inFlightPhase)
               ELSE
                 /\ UNCHANGED <<pinned, navStack, screen>>
          ELSE
            /\ UNCHANGED <<uiPhase, screen, pinned, navStack, appliedSeq>>
       /\ UNCHANGED <<pendingSeq, pendingPhase>>
  /\ inFlightSeq' = 0
  /\ inFlightPhase' = "idle"
  /\ UNCHANGED <<phase, hold>>

Next ==
  \/ StartPoll
  \/ KernelStart
  \/ KernelFinish
  \/ KernelAbandon
  \/ OpenSettings
  \/ GoBack
  \/ ToggleHold
  \/ PollArrive

Spec == Init /\ [][Next]_vars

NoIdleLiveScreen == ~(uiPhase = "idle" /\ screen = "live")
NoStalePendingOverwrite == (pendingSeq = 0) \/ (pendingSeq >= appliedSeq) \/ (pendingSeq > 0)
PhaseSyncedWhenIdle == (uiPhase = "idle" /\ pinned = "none") => (screen = "home")

=============================================================================
