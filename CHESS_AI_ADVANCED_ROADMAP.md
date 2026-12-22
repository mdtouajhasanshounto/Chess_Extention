# SHANTO CHESS AI — Advanced Product Roadmap
## Your Personal Chess Intelligence System

**Project:** SHANTO CHESS AI  
**Target platform:** Windows desktop  
**UI framework:** Python + PySide6  
**Chess rules / PGN:** python-chess  
**Engine:** Stockfish 19 (existing local engine)  
**Database:** SQLite  
**Primary goal:** Play, analyze, learn, and improve through a persistent personal chess intelligence system.

> **Product vision:** SHANTO CHESS AI should do more than show the engine's best move. It should preserve every game, explain important mistakes, detect recurring weaknesses across games, and turn those weaknesses into personalized training.

---

## 1. Product principles

1. **Desktop-first:** Build a premium, responsive Windows application. Do not replace the desktop app with a web UI.
2. **Preserve working foundations:** Keep existing chess rules, `ChessState`, board interaction, Stockfish integration, recognition modules, and tested behavior unless a change is necessary and approved.
3. **One authoritative chess state:** `ChessState` / python-chess remains the source of truth for legal moves, FEN, PGN and game state.
4. **Engine facts vs coaching explanations:** Stockfish supplies objective evaluations and candidate lines. The Coach layer explains those facts and identifies patterns; it must not invent chess variations.
5. **Local-first and private:** Store games and analysis locally. Cloud AI must be optional, not required for core functionality.
6. **Non-blocking UI:** Engine analysis, imports, reports and batch processing must run outside the UI thread, with progress and cancellation.
7. **Reproducible analysis:** Store engine version, depth, MultiPV, time limit and analysis settings with each result.
8. **Safe migration:** Back up the database and preserve existing user data before schema changes.

---

## 2. Main application navigation

Recommended primary navigation:

- Dashboard
- Play vs Stockfish
- Position Analysis
- Game Archive
- Game Review
- My Weaknesses
- Personal Training
- Opponents
- Opening Lab
- Endgame Lab
- Progress
- Settings

The current Play and Position Analysis workflows must remain available. New sections should be integrated into the existing PySide6 shell rather than built as disconnected prototypes.

---

## 3. Game Archive and game folders

### 3.1 Required game metadata

Each saved game should support:

- Unique game ID
- Your display name
- Opponent display name
- White player and Black player
- Your color
- Result: 1-0, 0-1, 1/2-1/2, or unknown
- Date and local time
- Time control, if known
- Opening name and ECO code, if available
- Total plies / moves
- Game source: manually played, imported PGN, or other supported source
- Notes and tags
- PGN
- Analysis status and analysis settings
- Created and updated timestamps

The user must be able to edit names and metadata after saving. Do not assume the opponent's name is known during a live game; ask for it at save time or allow “Unknown opponent”.

### 3.2 Archive organization

Use SQLite as the searchable source of truth. A human-readable folder export can be created for each game.

Suggested structure:

```text
D:\CHESS\
├── games\
│   ├── 2026\
│   │   ├── December\
│   │   │   ├── 20261222_103000_MD_SHANTO_vs_RAHIM_<game-id>\
│   │   │   │   ├── game.pgn
│   │   │   │   ├── metadata.json
│   │   │   │   ├── analysis.json
│   │   │   │   └── report.html
│   └── exports\
├── data\
│   ├── chess_ai.sqlite3
│   ├── backups\
│   └── cache\
├── reports\
├── engine\
└── app\
```

Use a safe slug plus a unique ID to prevent folder collisions when two games have the same player names and date. Sanitize Windows-invalid filename characters. Do not use folders as the only database; folders are export/backup artifacts.

### 3.3 Archive features

- Search by player, opponent, date, result, opening, tag and analysis status.
- Filter by wins, losses, draws, color and time period.
- Sort by newest, oldest, opponent, accuracy or move count.
- Open a saved game on the analysis board.
- Re-run analysis with new settings.
- Export PGN, JSON and HTML/PDF report.
- Bulk import PGN files.
- Detect duplicate imports using a stable game fingerprint.
- Delete/archive games with confirmation and recoverable backup where feasible.

---

## 4. Automatic game analysis

Analyze every half-move from the saved PGN using Stockfish.

### 4.1 Per-move analysis data

For each position and played move, record:

- Ply number and move number
- Side to move
- Played move in SAN and UCI
- Position FEN before the move
- Engine best move and up to three candidate moves
- Evaluation before and after the played move, normalized to the same perspective
- Evaluation loss / centipawn loss
- Mate score when applicable
- Principal variation for each candidate
- Search depth, nodes or time, MultiPV and engine version
- Classification and classification confidence / reason
- Whether the position is forced, tactical, or has a narrow set of reasonable moves, where measurable

### 4.2 Move labels

Use understandable categories such as:

- Best
- Excellent / Good
- Inaccuracy
- Mistake
- Blunder
- Forced (optional annotation)

Do not label a move “Brilliant” merely because it is not the engine's first choice or because it is a sacrifice. A “Brilliant” label requires a separate, conservative definition and should be postponed until validated.

### 4.3 Correct classification rules

- Compare the evaluation before and after the played move from a consistent player's perspective.
- Handle side-to-move sign changes correctly.
- Account for mate scores and forced sequences.
- Avoid treating every small centipawn difference as a mistake.
- Use configurable thresholds, not hard-coded assumptions.
- Calibrate thresholds by position type and game phase where justified.
- Re-analyze suspicious classifications at a deeper setting.
- Do not claim that a move is objectively losing based on a shallow or incomplete search.
- Show “uncertain / needs deeper analysis” when the engine result is unstable.

Suggested initial thresholds may be used only as a starting configuration. Validate them against a set of known positions before treating them as authoritative.

### 4.4 Game review screen

The review should show:

- Interactive board with move navigation
- Move list with colored classifications
- Evaluation graph
- Best move and played move
- Up to three candidate moves
- Engine principal variation
- “Why this move is better” explanation
- “What changed after my move?” summary
- Jump to previous / next mistake
- Re-analyze current position
- Show/hide arrows and evaluation bar

The user must be able to step through the suggested variation without altering the original saved game.

---

## 5. Mistake explanation and counterfactual analysis

For each important mistake, provide a structured explanation:

1. **Your move:** The move actually played.
2. **Better move:** The engine's best or strongest practical candidate.
3. **Evaluation change:** Explain the estimated change, with the evaluation perspective clearly stated.
4. **Opponent's strongest reply:** Show the engine's line.
5. **Tactical or positional reason:** Examples include hanging piece, missed check, fork, pin, overloaded defender, king safety, weak square, lost tempo, poor trade, passed pawn or endgame technique.
6. **Practical lesson:** One short actionable lesson.
7. **Alternative line:** Show a legal continuation from the original position.

Important: explanations must be grounded in the board and engine line. If the system cannot confidently identify the tactical motif, say “The engine prefers this line; motif not confidently identified” rather than inventing a reason.

### What-if analysis

Allow the user to compare:
- Actual played move and resulting position
- Best alternative and resulting position
- Evaluation after each line
- Next several engine moves for each branch

Use a separate analysis variation tree. Never overwrite the original PGN.

---

## 6. Repeated Mistake Intelligence

This is a core differentiator.

The system should aggregate evidence from multiple games and identify recurring mistake patterns.

### 6.1 Pattern categories

Initial taxonomy:

- Hanging or undefended pieces
- Missed opponent threats
- Missed checks, captures or threats (CCT)
- Forks, pins, skewers and discovered attacks
- Back-rank weaknesses
- King safety and exposure
- Opening development / center control
- Premature attacks
- Poor exchanges
- Pawn structure weaknesses
- Passed-pawn handling
- Rook / minor-piece endgame technique
- Time-pressure mistakes (only when clock data exists)

### 6.2 Pattern record

For each detected pattern, store:

- Pattern ID and category
- Number of occurrences
- Number of distinct games
- Dates of first and latest occurrence
- Example game IDs and move numbers
- Severity distribution
- Detection confidence
- Recent trend: improving, stable or worsening
- Suggested training topic

Do not count several similar engine annotations in one game as independent proof of a persistent weakness without deduplication. Prefer game-level evidence and show the sample size.

### 6.3 Weakness dashboard

Display:
- Most frequent recurring weaknesses
- Most costly recurring weaknesses
- Weaknesses by opening / middlegame / endgame
- White vs Black comparison
- Recent trend over the last 10, 20 and 50 games
- Click-through examples from actual games
- “Why this may be happening” as a hypothesis, not a diagnosis
- Recommended practice focus

### 6.4 Coach feedback example

> “Across your last 20 analyzed games, missed tactical threats appeared in 7 games. Several examples involved an opponent's immediate capture or check. Before choosing a move, scan checks, captures and threats for both sides.”

The system must state the sample size and link to the source games.

---

## 7. Personal Chess Coach

The Coach combines engine results, repeated patterns and training history.

For each recommendation:
- State the observed evidence.
- Explain why it matters.
- Recommend one concrete habit.
- Link to one or more source games.
- Track whether the pattern improves in later games.

Keep coaching language concise and beginner-friendly. Support Bangla and English explanations. The coach must distinguish verified engine facts from inferred learning advice.

Cloud AI can optionally rewrite verified analysis into natural language. Core analysis must work offline.

---

## 8. Automatic Training and Puzzle Generator

Generate training positions from the user's own mistakes and missed opportunities.

### Workflow

1. Select a reviewed game position.
2. Confirm the position is legal and suitable as a puzzle.
3. Store the side to move, FEN, solution line, acceptable alternatives and source game.
4. Ask the user to find the move.
5. Provide optional hint.
6. Check the user's move against engine-verified acceptable solutions.
7. Explain the solution.
8. Schedule the puzzle for later review.

### Puzzle features

- Puzzles from own games
- Theme filters: fork, pin, mate, defense, endgame, etc.
- Difficulty estimate
- Hint and reveal answer
- Attempts, accuracy and solve time
- Spaced repetition / due date
- Favorite and archive
- Progress by theme

Do not turn every mistake into a puzzle. Some mistakes are strategic or difficult to convert into a clear tactical exercise. Mark unsuitable positions as review examples instead.

---

## 9. Opponent Intelligence

Create a profile for each opponent name, with the ability to merge or rename duplicate profiles.

Show:
- Games played against the opponent
- Wins, losses and draws
- Results as White and Black
- Openings used in those games
- Repeated patterns in the opponent's play, when sample size is sufficient
- Your recurring mistakes against that opponent
- Links to all head-to-head games

Avoid claiming a reliable “playing style” from one or two games. Show sample size and confidence.

---

## 10. Opening and Endgame Intelligence

### Opening Lab

- Opening name and ECO identification
- User's results by opening
- Common move deviations from reference lines, if a reference database is available
- Positions where the user repeatedly makes mistakes
- Opening repertoire notes
- Practice positions from the user's own games

Do not claim opening theory accuracy without a trusted opening reference source.

### Endgame Lab

- Detect common endgame material classes
- Review king activity, passed pawns, opposition and rook activity
- Identify missed wins, missed draws and avoidable losses
- Create suitable endgame practice positions
- Show engine lines and explain practical technique

---

## 11. Progress and performance dashboard

Track trends over time:

- Games played, wins, losses and draws
- Accuracy, if the chosen accuracy formula is documented
- Inaccuracies, mistakes and blunders per game
- Average centipawn loss, with methodology shown
- Opening / middlegame / endgame performance
- White vs Black performance
- Recurring weakness frequency
- Puzzle accuracy and completion
- Improvement over last 10 / 20 / 50 games

Avoid presenting one accuracy number as an official rating. Clearly label all metrics and formulas.

---

## 12. Blunder Prevention Assistant (live play)

Optional pre-move safety check:

- Warn if a move appears to hang a piece.
- Warn about immediate opponent checks, captures or tactical threats.
- Warn if king safety changes significantly.
- Allow the user to continue anyway.
- Never make a move automatically.
- Never block a legal move.
- Keep the feature optional and responsive.

To avoid slowing down play, use a fast shallow check first and allow deeper analysis on demand. Clearly label the warning as provisional.

---

## 13. UI / UX requirements

Design direction:
- Premium dark desktop UI
- Graphite / navy background with restrained gold or amber accents
- Clear typography and strong contrast
- Consistent spacing and component states
- Professional chessboard and piece assets
- Responsive layouts with splitter-based resizing
- No overlapping cards or clipped controls
- Keyboard accessibility where practical

Main layout:
- Left navigation
- Center board / review workspace
- Right analysis / coach panel
- Bottom or secondary area for move list and evaluation graph

Maintain the existing minimum target window size and resizing goals from the project baseline. Do not regress the current board interaction or Stockfish workflow.

The image in `images/shanto_chess_ai_visual_blueprint.png` is a **visual concept reference**, not a pixel-perfect specification or a screenshot of the current application. Treat its text and sample numbers as illustrative only.

---

## 14. Technical architecture

Suggested modular architecture:

```text
app/
├── core/
│   ├── chess_state.py
│   ├── game_session.py
│   └── move_validation.py
├── engine/
│   ├── stockfish_service.py
│   ├── analysis_worker.py
│   ├── analysis_config.py
│   └── engine_models.py
├── database/
│   ├── db.py
│   ├── migrations/
│   ├── game_repository.py
│   ├── player_repository.py
│   ├── analysis_repository.py
│   └── training_repository.py
├── games/
│   ├── pgn_importer.py
│   ├── pgn_exporter.py
│   ├── game_archive_service.py
│   └── game_export_service.py
├── analysis/
│   ├── game_analyzer.py
│   ├── move_classifier.py
│   ├── evaluation_normalizer.py
│   ├── variation_service.py
│   └── motif_detector.py
├── intelligence/
│   ├── weakness_analyzer.py
│   ├── pattern_aggregator.py
│   ├── opponent_analyzer.py
│   ├── progress_analyzer.py
│   └── recommendation_service.py
├── training/
│   ├── puzzle_generator.py
│   ├── puzzle_validator.py
│   ├── training_scheduler.py
│   └── training_service.py
├── reports/
│   ├── html_report.py
│   └── pdf_report.py
└── ui/
    ├── dashboard/
    ├── play/
    ├── analysis/
    ├── archive/
    ├── review/
    ├── weaknesses/
    ├── training/
    ├── opponents/
    ├── opening_lab/
    ├── progress/
    └── settings/
```

This is a target organization, not an instruction to blindly move existing files. Integrate incrementally and preserve existing module contracts.

### Background task requirements

- Use QThread / worker pattern or the project's established equivalent.
- Never run long Stockfish analysis on the GUI thread.
- Support cancellation and clean engine shutdown.
- Avoid concurrent commands on a single engine process unless explicitly supported by the service.
- Use bounded engine processes and resource settings.
- Show progress and allow the user to continue using the app.
- Cache completed analysis by position and settings.

### Stockfish configuration

Reuse the existing local Stockfish 19 executable and existing tested configuration as the baseline. Keep Threads, Hash, MultiPV and depth/time limits configurable. Do not silently change the user's current engine settings.

---

## 15. SQLite data model (suggested)

Core tables:

- `games`: game metadata and PGN
- `players`: normalized player profiles
- `game_players`: player-to-game mapping and color
- `move_analyses`: per-ply evaluation and classification
- `engine_runs`: reproducible engine settings and version
- `variations`: candidate lines and PV data
- `mistake_patterns`: detected pattern instances
- `weakness_summaries`: aggregated user-level pattern metrics
- `puzzles`: generated training positions and solutions
- `puzzle_attempts`: user attempts and outcomes
- `training_sessions`: session history
- `notes_tags`: optional game annotations and tags

Use migrations, indexes and foreign keys. Store PGN as text and use a stable game ID. Avoid storing the same full analysis payload redundantly in multiple tables.

---

## 16. Development roadmap

Implement in dependency order:

### Phase 1 — Game Archive + PGN Database
- SQLite schema and migrations
- Save live games with player names
- PGN import / export
- Archive list, search and filters
- Per-game folder export
- Duplicate detection and backup

**Exit criteria:** A game can be saved, reopened, searched, exported and restored without losing moves or metadata.

### Phase 2 — Full Automatic Game Analysis
- Background analysis worker
- Per-ply Stockfish analysis
- MultiPV and variation storage
- Evaluation graph data
- Progress and cancellation
- Re-analysis settings and cache

**Exit criteria:** Imported and newly played PGNs can be analyzed without freezing the UI; analysis is reproducible.

### Phase 3 — Mistake Detection + Explanation
- Evaluation normalization
- Classification thresholds
- Mate-score handling
- Move review UI
- Best move and alternative lines
- Evidence-grounded explanation

**Exit criteria:** Known test positions are classified correctly; side-to-move perspective and mate scores are tested.

### Phase 4 — Repeated Mistake Intelligence
- Motif taxonomy
- Per-game deduplication
- Pattern aggregation
- Weakness dashboard
- Source-game links and sample sizes

**Exit criteria:** The same pattern across multiple games is aggregated correctly and can be traced to source positions.

### Phase 5 — Personal Chess Coach
- Evidence-based recommendations
- Bangla / English explanation
- Habit suggestions
- Improvement tracking

**Exit criteria:** Every recommendation links to evidence and separates facts from hypotheses.

### Phase 6 — Opponent Intelligence
- Player profile management
- Head-to-head statistics
- Color and opening breakdown
- Sample-size-aware style observations

### Phase 7 — Training & Puzzle Generator
- Puzzle candidate extraction
- Position validation
- Acceptable solution checking
- Hints, attempts and spaced repetition

### Phase 8 — Opening & Endgame Intelligence
- Opening statistics and repertoire notes
- Endgame classification and review
- Practice positions

### Phase 9 — Progress Dashboard
- Trend charts
- Metric definitions
- Filters and date ranges
- Data export

### Phase 10 — Professional Reports
- HTML and PDF game reports
- Weakness summaries
- Printable training plans

### Phase 11 — Final Integration + QA
- Full regression testing
- Real GUI verification on Windows
- Resize and DPI checks
- Engine cancellation and shutdown tests
- Database backup / restore tests
- Performance and memory checks
- Final documentation and release packaging

---

## 17. Testing and acceptance checklist

### Chess correctness
- Legal move validation
- FEN and PGN round-trip
- Castling, en passant, promotion
- Checkmate, stalemate, repetition and draw rules
- SAN/UCI conversion
- Correct side-to-move evaluation normalization

### Analysis correctness
- Best move and MultiPV storage
- Mate score handling
- Stable classification tests
- Deep re-analysis behavior
- PV replay legality
- Engine version and settings recorded

### Data integrity
- Save / load / edit / delete
- Duplicate PGN import
- Database migration
- Backup and restore
- Missing or corrupted analysis recovery
- Windows-safe folder naming

### UI and performance
- No GUI freeze during analysis
- Cancellation works
- Engine closes cleanly
- Resize without overlap
- High-DPI display checks
- Long game archive remains responsive
- No regression in Play vs Stockfish or Position Analysis

### Intelligence quality
- Pattern deduplication
- Minimum sample size
- Source game traceability
- No unsupported causal claims
- Puzzle solutions validated
- Trend calculations use consistent definitions

---

## 18. Implementation rules for the development agent

1. First inspect the current repository and existing tests. Do not assume the target architecture already exists.
2. Read the latest project status and preserve existing completed phases.
3. Do not rewrite the application from scratch.
4. Do not replace PySide6 with a web UI.
5. Do not remove Recognition or existing Stockfish functionality.
6. Do not change the authoritative chess state model.
7. Work in small, testable phases in the roadmap order.
8. Before each phase, list files expected to change and the migration impact.
9. Add focused tests with every service or schema change.
10. Run existing regression tests after each phase.
11. Do not commit, push, delete or overwrite user data unless explicitly authorized.
12. Do not claim completion without test output and a clear list of unverified items.
13. Keep engine work off the GUI thread.
14. Use real engine results; never fabricate analysis examples as actual game results.
15. Report limitations, assumptions and remaining risks honestly.

---

## 19. First implementation task

Begin with **Phase 1 — Game Archive + PGN Database**.

Before coding:
- Inspect the current `D:\CHESS` project structure.
- Identify the existing game state, PGN handling, player metadata and save/load mechanisms.
- Identify current tests and create a baseline.
- Propose the smallest safe SQLite schema and migration.
- Confirm how a completed Play vs Stockfish game is captured and how imported PGNs will enter the archive.

Then implement Phase 1 only. Do not start Phase 2 until Phase 1 tests pass and the user approves the next phase.

---

## 20. Reference files

- `images/shanto_chess_ai_visual_blueprint.png` — generated visual concept board for the proposed product direction.

**Remember:** The visual is inspiration. Functional correctness, a stable desktop experience, reliable engine analysis, and traceable learning insights take priority over decorative UI.
