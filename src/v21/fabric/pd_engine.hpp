#pragma once
#define SF_PREFILL_OBSERVER24 1
#include "../cost/batch.hpp"
#include "../fast/merge_span.hpp"
#if SF_QUIET24
#include "../fast/quiet24.hpp"
#endif
#include "../fast/progress_front.hpp"
#include "../fast/write_retry.hpp"
#include "flow_link.hpp"
#include "step_kv.hpp"
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <utility>
#include <vector>

namespace sf21 {

struct PdHost {
    int pages, page_bytes;  // pages per decoder's host partition
    bool shared;            // one physical FIFO, or PD and host FIFOs fleet-wide
};

struct PdArrival {
    int id, prompt, proposed_p;
    std::int64_t time_ns;
};

enum class DmaKind { PD, Write, Read, Migration };

enum class PdCacheMode { Local, Demand, Prefetch };

struct PdCachePolicy {
    PdCacheMode mode = PdCacheMode::Local;
    std::int64_t budget_pages = 0, report_delay_ns = 0, ttl_ns = 0;
    bool move_source = false;
    bool idle_only = false; // require every migration link to be free at submission
    bool watch_load = false; // also reconsider active prompts on D load changes
    std::int64_t probe_ns = 0; // optional delay from actual P admission to first lookup
};

enum class PdMoveState { Queued, Copied, Moved, Cancelled, Conflict };

struct PdMove {
    std::int64_t serial;
    int id, from, to, key, pages;
    bool prefetch;
    PdMoveState state;
};

struct PdMoveHit {
    std::int64_t serial;
    int id, d, key, pages;
};

enum class PdWaitReason { PendingKey, Pinned, HostLocked, Writing, Migration, Loan, Slot, Step };
enum class PdReception { Pages, Slots, Step, Poll };
enum class PdReadyOrder { Ready, Reserve, Arrival };
struct PdSourceAck { std::int64_t serial; int id,p,pages; };
struct PdAck {
    std::int64_t serial, received_ns;
    int id,d;
    bool cancelled;
};
struct PdLiveOptions {
    bool decode_first=false;
    bool prefill_cache=false;
    bool coalesce=false;
    PdReception reception=PdReception::Pages;
    bool source_step=false;
    bool repeat_inflight=false;
    PdReadyOrder order=PdReadyOrder::Ready;
    bool fractional=false;
};
struct PdReconciled { int id,d,pages; };
struct PdWait {
    int id, d;
    PdWaitReason reason;
};

struct PdRestore {
    std::int64_t serial;
    int id, d, key, pages;
};

struct PdCommand {
    DmaKind kind;
    int id, d, lane, key, pages;
    std::int64_t serial, bytes, queued_ns, start_ns, end_ns;
};

struct PdReservation {
    int id, p, d;
    int prompt_pages, full_pages, hit_pages, active_hit_pages, restored_pages, pd_pages;
};

struct PdUnlock {
    int id, p;
};

// Live receipts. A selected decoder can still wait for its first reservation.
struct PdAdmission { int id, p, pages; };
struct PdPlacement { int id, p, d; };
enum class PdPrefillOp { Admit, Publish, Reserve, Unlock, Wait };
using PdPrefillObserver=std::function<void(std::int64_t,int,int,int,bool)>;
struct PdPrefillEvent {
    PdPrefillOp op;
    int id,p,lookup,reused,shared,evicted,pinned,idle,lease,miss;
    int batch_pages=0;
};
struct PdBatchShare { int p,id,producer,start_page,pages,prior_pages; };

struct PdCancelled {
    int id, p, d, outputs;
    std::int64_t requested_ns, released_ns, first_ns;
};

struct PdFinish {
    int id, p, d, output;
    std::int64_t arrival_ns, admit_ns, first_ns, reserve_ns, start_ns, ready_ns, decode_ns, finish_ns;
    bool capacity = false; // stopped without space to verify the next step
};

struct PdStaged {
    PdStep step;
    int granted, pages_before, pages_staged;
};

struct PdCommit {
    int id, d, key, end; // end in full pages, not tokens
    bool reused;
};
struct PdRedirect {
    int id, from, to;
};
struct PdLoan {
    int worker, before, after; // pages borrowed by D from its paired P
    int p_used, pinned, idle, write_locked, discarded;
};
struct PdMemory {
    int p_pages, d_pages, p_floor, limit, borrowed;
};

// One timestamp. Shared links issue with end_ns=-1 until delivered. Only
// retired/unlocked/published events may change the online observer's view.
struct PdChanges {
    std::int64_t time_ns;
    std::vector<PdFinish> finished;
    std::vector<std::int64_t> retired;
    std::vector<PdUnlock> unlocked;
    std::vector<PdReservation> reserved;
    std::vector<PdCommand> issued;
    std::vector<PdCommand> delivered;
    std::vector<PdFlowSlice> slices;
    std::vector<int> published;
    std::vector<PdMove> moves; // queued and terminal records, matched by serial
    std::vector<PdMoveHit> migration_hits;
    std::vector<PdWait> waits;
    std::vector<PdRestore> restores;
    std::vector<PdHop> hops; // explicit topology only
    std::vector<PdCancelled> cancelled;
    std::vector<PdStaged> staged;
    std::vector<PdStepEvent> steps;
    std::vector<PdCommit> committed;
    std::vector<PdRedirect> redirected;
    std::vector<PdLoan> loans;
    std::vector<PdAdmission> admitted;
    std::vector<PdPlacement> selected;
    std::vector<PdPrefillEvent> prefill;
    std::vector<PdBatchShare> batch_shares;
    std::vector<PdAck> acknowledged;
    std::vector<PdSourceAck> held_sources;
    std::vector<PdReconciled> reconciled;
};

struct PdResources {
    int pinned, idle, write_locked, host_used, host_read_locked;
    std::int64_t rounds;
};

enum class PdStage { Prefill, Decode };
enum class PdWorkerState { Starting, Serving, Draining, Offline };
struct PdWindow {
    std::int64_t ready_ns = 0;
    std::int64_t drain_ns = -1; // negative one keeps the worker available
};
struct PdRound {
    PdStage stage;
    int worker;
    std::int64_t start_ns, launch_ns, token_ns;
    std::span<const Grant> grants;
};
using PdClock = std::function<std::int64_t(const PdRound&)>;
using PdProgress = std::function<std::int64_t(PdStage,int,std::int64_t,std::span<const std::int64_t>)>;

// The caller owns the calendar and the override. The native scheduler owns
// outstanding counts, page references, batches and physical link service.
class PdEngine {
    struct Impl;
    std::unique_ptr<Impl> state_;
    explicit PdEngine(std::unique_ptr<Impl> state);
public:
    PdEngine(const std::string& input, const std::string& config, PdHost host,
             PdClock clock = {});
    ~PdEngine();
    // After begin (including a pending assignment) or schedule. External
    // owners supply their own copies of every stateful callback.
    std::unique_ptr<PdEngine> fork(PdClock clock = {}, PdGeneration hooks = {},
                                   PdProgress progress = {}) const;
    int prefillers() const;
    int decoders() const;
    bool fixed() const;
    // Before begin: use the trace as zero-time templates, not arrivals.
    // Each submit during begin..schedule creates a new physical request.
    void dynamic();
    int templates() const;
    std::pair<int, int> shape(int template_id) const;
    int submit(int template_id);
    // Bind one dynamic attempt without changing its tenant or prefix namespace.
    // The actual D reservation still waits for P completion.
    void pin_decoder(int physical, int decoder);
    // In a fixed-output dynamic workflow, a new stop tied with the last token
    // loses on either worker. Does not change pre-existing or in-flight stops.
    // decode_first charges all output tokens to D, including one-token jobs.
    void live_terminals(PdLiveOptions options={});
    // now, P worker, publishing dispatch, page in that prompt, present.
    // Changes follow the physical cache; observer delay belongs to the router.
    void observe_prefill(PdPrefillObserver fn);
    // A history can change the prompt length. Keep only the template output limit.
    int submit_content(int template_id, std::span<const std::uint64_t> tokens, int model, int tenant);
    void generation(PdGeneration hooks); // opt in before first begin, requires dynamic()
    // Dynamic deployment controls. Explicit pools form an allow-list.
    void decoder_pool(int tenant, int model, std::vector<int> workers);
    void redirect_on_drain(); // only unreserved requests may change D
    void colocate(); // pair Pi/Di on one compute timeline with fixed page partitions
    void borrow(int worker, int p_floor, int limit); // dynamic, after colocate()
    PdMemory memory(int worker) const;
    void content(int physical, int tenant, int model,
                 std::span<const std::uint64_t> tokens = {}); // after submit, before assign
    void require_context(int limit_tokens) const;
    // Indexed by request ID. Single-output jobs must use d = -1.
    void fix_routes(std::vector<std::pair<int, int>> mapping);
    void cache_policy(PdCachePolicy policy); // before first begin
    void topology(PdTopology paths);        // replaces the default physical FIFO layout
    void share_links(PdSharing mode=PdSharing::Weighted, PdPagePolicy pages=PdPagePolicy::Whole);
    // Between begin and schedule. Preserve the current hop and all prior work.
    void reroute(std::int64_t serial,std::span<const int> remaining_path);
    // Optional device DAG. Clock starts a batch. Progress resumes on a local
    // timer or actual wire receipts. Return delay, -1 waiting, or 0 finished.
    void progress(PdProgress hook);
    std::int64_t send_wire(std::span<const int> path, std::int64_t bytes, int weight=1);
    // Only inside PdClock. Inspect changes.hops after schedule() for these bookings.
    PdWireSlot reserve_wire(std::span<const int> path, std::int64_t ready_ns, std::int64_t bytes);
    void window(PdStage stage, int worker, PdWindow interval);
    PdWorkerState worker_state(PdStage stage, int worker) const;
    void cancel_migration(std::int64_t serial); // abort publication, retain FIFO booking
    void cancel_at(int id, std::int64_t at_ns); // future time, even after dispatch
    int outstanding(int p) const;
    int used_p(int p) const;
    int leased_p(int p) const; // logical pages, including multiple readers
    PdResources resources(int d) const;
    void audit_owners() const;  // optional full ownership reconstruction

    std::int64_t next_ns() const; // -1 when no native event remains. Live callers also check drained().
    const PdChanges& begin(std::int64_t now);     // valid until next begin
    const PdChanges& current() const;             // same frame, including on a fork
    // false skips the least scan (-1). Fixed routes remain authoritative.
    std::optional<PdArrival> pending(bool suggest = true) const;
    void assign(int id, int actual_p);            // consumes one arrival
    void schedule();                              // close this timestamp
#if SF_QUIET24
    bool quiet_decode24(std::int64_t external, Quiet24& run);
#endif
    // Explicit folding only. The returned view expires at the next begin.
    const std::optional<PdSpan>& schedule(std::int64_t external_ns, int quiet);
    // Counts proposals passed to fold_pd, before any subsequent shorten().
    const PdFoldStats& fold_stats() const;
    // Optional asynchronous D plan, valid until shorten() or begin().
    const PdMerge* merged() const;
    void enable_merge();
    void enable_write_retry();
    const WriteRetry& write_retry() const;
    void enable_feedback(); // local retirement after event barriers
    const ProgressFrontier& frontier() const;
    void shorten(std::int64_t earlier_ns);
    bool drained() const; // dynamic caller must also resolve the external graph
};

} // namespace sf21
