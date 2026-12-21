const reportDate = document.querySelector("#report-date");
const mobileMenuButton = document.querySelector("#mobile-menu-button");
const primaryNavigation = document.querySelector("#primary-navigation");
const landingNavigation = document.querySelector("#landing-navigation");
const navigationLinks = document.querySelectorAll("#primary-navigation .nav-link");
const navSignInButton = document.querySelector("#nav-sign-in");
const googleSignInButton = document.querySelector("#google-sign-in");
const emailSignUpButton = document.querySelector("#email-sign-up");
const dailyReportView = document.querySelector("#daily-report");
const historyView = document.querySelector("#history");
const refreshButton = document.querySelector("#refresh-button");
const refreshLabel = document.querySelector("#refresh-label");
const emailAssistantForm = document.querySelector("#email-assistant-form");
const emailAssistantQuestion = document.querySelector("#email-assistant-question");
const emailAssistantSubmit = document.querySelector("#email-assistant-submit");
const emailAssistantAnswer = document.querySelector("#email-assistant-answer");
const reportNotice = document.querySelector("#report-notice");
const refreshProgress = document.querySelector("#refresh-progress");
const historyList = document.querySelector("#history-list");
const historyDetail = document.querySelector("#history-detail");
const appLoading = document.querySelector("#app-loading");
const authGate = document.querySelector("#auth-gate");
const workspaceShell = document.querySelector("#workspace-shell");
const authError = document.querySelector("#auth-error");
const authRetry = document.querySelector("#auth-retry");
const clerkUserButton = document.querySelector("#clerk-user-button");
const accountControls = document.querySelector("#account-controls");
const accountMenu = document.querySelector("#account-menu");
const accountMenuTrigger = document.querySelector("#account-menu-trigger");
const accountMenuPanel = document.querySelector("#account-menu-panel");
const gmailSettings = document.querySelector("#gmail-settings");
const gmailStatusChip = document.querySelector("#gmail-status-chip");
const gmailStatusMessage = document.querySelector("#gmail-status-message");
const gmailConnectLink = document.querySelector("#gmail-connect-link");
const gmailDisconnectButton = document.querySelector("#gmail-disconnect-button");
const gmailRefreshStatusButton = document.querySelector("#gmail-refresh-status-button");
const apiBaseUrl = (
  document.querySelector('meta[name="api-base-url"]')?.content || ""
).replace(/\/+$/, "");
let historyListRequestId = 0;
let historyDetailRequestId = 0;
let frontendConfig = null;
let clerkInstance = null;
let activeClerkUserId = null;
let userButtonMounted = false;
let authTransitionId = 0;

class ReportApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ReportApiError";
    this.status = status;
  }
}

async function makeApiHeaders(accept = "application/json") {
  const headers = { Accept: accept };
  const auth = window.emailAssistantAuth;
  if (typeof auth?.getToken === "function") {
    const token = await auth.getToken();
    if (token !== null && token !== undefined) {
      if (typeof token !== "string" || !token.trim()) {
        throw new TypeError("The authentication provider returned an invalid token.");
      }
      headers.Authorization = `Bearer ${token}`;
    }
  }
  return headers;
}

async function apiRequest(path, { accept, ...options } = {}) {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...options,
    cache: "no-store",
    credentials: "same-origin",
    headers: {
      ...(await makeApiHeaders(accept)),
      ...options.headers,
    },
  });
  if (!response.ok) {
    let message = "";
    try {
      const payload = await response.json();
      message = typeof payload.detail === "string" ? payload.detail : "";
    } catch (error) {
      if (!(error instanceof SyntaxError)) {
        throw error;
      }
    }
    throw new ReportApiError(message || `The report service returned ${response.status}.`, response.status);
  }
  return response;
}

async function apiJson(path) {
  const response = await apiRequest(path);
  const payload = await response.json();
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new TypeError("The report service returned an invalid response.");
  }
  return payload;
}

function describeApiError(error, operation) {
  if (error instanceof ReportApiError) {
    if (error.status === 401) {
      if (error.message === "Invalid bearer token.") {
        return "Clerk rejected this session token. Check that CLERK_AUTHORIZED_PARTIES includes this app's exact origin and that CLERK_JWT_TEMPLATE produces an aud claim matching CLERK_AUDIENCE, then sign in again.";
      }
      return "Your sign-in is required or has expired. Sign in again to continue.";
    }
    if (error.status === 403) {
      return error.message || "Google access is unavailable. Reconnect Gmail and grant read access.";
    }
    if (error.status === 404 && operation === "history detail") {
      return "That saved report is no longer available.";
    }
    if (error.status >= 500) {
      return error.message || "The report service is temporarily unavailable. Try again shortly.";
    }
    return error.message;
  }
  if (error instanceof TypeError && error.message.includes("fetch")) {
    return "Could not reach the report service. Check that the backend is running.";
  }
  return error instanceof Error ? error.message : "The report could not be loaded.";
}

async function askEmailAssistant(question) {
  const requestAuthTransitionId = authTransitionId;
  emailAssistantSubmit.disabled = true;
  emailAssistantSubmit.setAttribute("aria-busy", "true");
  emailAssistantAnswer.textContent = "Searching your inbox…";
  emailAssistantAnswer.className = "email-assistant-answer";
  emailAssistantAnswer.hidden = false;
  try {
    const response = await apiRequest("/email-assistant", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    const payload = await response.json();
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    if (
      !payload ||
      typeof payload !== "object" ||
      typeof payload.answer !== "string" ||
      !payload.answer.trim()
    ) {
      throw new TypeError("The email assistant returned an invalid answer.");
    }
    emailAssistantAnswer.textContent = payload.answer;
  } catch (error) {
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    emailAssistantAnswer.textContent = describeApiError(error, "email assistant");
    emailAssistantAnswer.classList.add("is-error");
  } finally {
    if (requestAuthTransitionId === authTransitionId) {
      emailAssistantSubmit.disabled = false;
      emailAssistantSubmit.removeAttribute("aria-busy");
    }
  }
}

function setReportNotice(message, tone = "") {
  reportNotice.textContent = message || "";
  reportNotice.className = "report-notice";
  if (tone) {
    reportNotice.classList.add(`is-${tone}`);
  }
  reportNotice.hidden = !message;
}

function setRefreshButtonBusy(isBusy) {
  refreshButton.disabled = isBusy;
  refreshButton.setAttribute("aria-busy", String(isBusy));
  refreshLabel.textContent = isBusy ? "Refreshing…" : "Refresh inbox";
}

function currentUtcDate() {
  const now = new Date();
  return new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()),
  )
    .toISOString()
    .slice(0, 10);
}

async function loadSavedDailyReport(date = currentUtcDate(), showLoading = true) {
  const requestAuthTransitionId = authTransitionId;
  if (showLoading) {
    setReportNotice("Loading saved email analyses…");
    refreshButton.disabled = true;
  }
  try {
    const payload = await apiJson(
      `/daily-report/analyses?date=${encodeURIComponent(date)}`,
    );
    if (requestAuthTransitionId !== authTransitionId) {
      return null;
    }
    renderDailyReport(payload);
    if (showLoading) {
      setReportNotice(
        payload.total_emails === 0
          ? "No saved analyses for this date yet. Refresh your inbox to analyze messages."
          : "",
      );
    }
    return payload;
  } catch (error) {
    if (requestAuthTransitionId !== authTransitionId) {
      return null;
    }
    if (showLoading) {
      setReportNotice(describeApiError(error, "daily report"), "error");
    }
    throw error;
  } finally {
    if (showLoading && refreshButton.getAttribute("aria-busy") !== "true") {
      refreshButton.disabled = false;
    }
  }
}

function setProgressMessage(title, current, total) {
  const progressTitle = document.querySelector("#refresh-progress-title");
  const progressCount = document.querySelector("#refresh-progress-count");
  const progressBar = document.querySelector("#refresh-progress-bar");
  const progressCurrent = document.querySelector("#refresh-progress-current");

  progressTitle.textContent = title;
  progressCount.textContent = total > 0 ? `${current} of ${total} emails` : "";
  if (total > 0) {
    progressBar.max = total;
    progressBar.value = Math.min(current, total);
  } else {
    progressBar.removeAttribute("value");
  }
  progressCurrent.textContent = "";
  refreshProgress.hidden = false;
}

function validateReportEvent(event) {
  if (!event || typeof event !== "object" || Array.isArray(event)) {
    throw new TypeError("The report stream returned an invalid event.");
  }
  const requireCount = (key) => {
    if (!Number.isInteger(event[key]) || event[key] < 0) {
      throw new TypeError(`The report stream event has an invalid ${key}.`);
    }
  };
  const requireText = (key) => {
    if (typeof event[key] !== "string") {
      throw new TypeError(`The report stream event has an invalid ${key}.`);
    }
  };

  switch (event.type) {
    case "started":
      requireCount("total");
      requireText("message");
      break;
    case "progress":
      requireCount("current");
      requireCount("total");
      requireText("subject");
      requireText("message");
      break;
    case "email_completed":
      requireCount("current");
      requireCount("total");
      requireText("subject");
      if (
        !event.analysis ||
        typeof event.analysis !== "object" ||
        !["low", "medium", "high"].includes(event.analysis.priority) ||
        typeof event.analysis.summary !== "string" ||
        !Array.isArray(event.analysis.action_items)
      ) {
        throw new TypeError("The report stream returned an invalid email analysis.");
      }
      break;
    case "email_error":
      requireCount("current");
      requireCount("total");
      requireText("subject");
      requireText("message");
      break;
    case "completed":
      requireCount("successful");
      requireCount("failed");
      if (
        !["success", "partial"].includes(event.status) ||
        !event.report ||
        typeof event.report !== "object" ||
        Array.isArray(event.report) ||
        !Number.isInteger(event.report.total_emails) ||
        event.report.total_emails < 0 ||
        [
          "important_updates",
          "action_items",
          "deadlines",
          "events",
          "priority_emails",
        ].some((key) => !Array.isArray(event.report[key]))
      ) {
        throw new TypeError("The report stream returned an invalid completion event.");
      }
      break;
    case "error":
      requireText("message");
      break;
    default:
      throw new TypeError("The report stream sent an unsupported event.");
  }
  return event;
}

function handleReportEvent(event, progressState) {
  switch (event.type) {
    case "started":
      progressState.total = event.total;
      setProgressMessage("Checking Gmail", 0, event.total);
      document.querySelector("#refresh-progress-current").textContent =
        event.message;
      break;
    case "progress":
      progressState.total = event.total;
      progressState.current = event.current;
      setProgressMessage("Analyzing your email", event.current - 1, event.total);
      document.querySelector("#refresh-progress-current").textContent =
        `${event.current} of ${event.total}: ${event.subject}`;
      break;
    case "email_completed": {
      progressState.successful += 1;
      const progressList = document.querySelector("#refresh-progress-list");
      const row = makeElement(
        "li",
        "",
        `Analyzed ${event.current} of ${event.total}: ${event.subject}`,
      );
      progressList.prepend(row);
      while (progressList.childElementCount > 4) {
        progressList.lastElementChild.remove();
      }
      setProgressMessage(
        "Analyzing your email",
        event.current,
        event.total,
      );
      break;
    }
    case "email_error":
      progressState.failed += 1;
      progressState.current = event.current;
      document.querySelector("#refresh-progress-current").textContent =
        `Could not analyze ${event.current} of ${event.total}: ${event.subject}`;
      break;
    case "completed":
      progressState.completion = event;
      break;
    case "error":
      throw new Error(event.message);
  }
}

async function consumeReportStream(response, onEvent) {
  if (!response.body) {
    throw new Error("The report stream did not provide a response body.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completion = null;
  const processBlock = (block) => {
    const data = block
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!data) {
      return;
    }
    let parsed;
    try {
      parsed = JSON.parse(data);
    } catch (error) {
      if (error instanceof SyntaxError) {
        throw new TypeError("The report stream returned invalid event data.");
      }
      throw error;
    }
    const event = validateReportEvent(parsed);
    onEvent(event);
    if (event.type === "completed") {
      completion = event;
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || "";
      blocks.forEach(processBlock);
      if (done) {
        if (buffer.trim()) {
          processBlock(buffer);
        }
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
  if (!completion) {
    throw new Error("The report stream ended before the report completed.");
  }
  return completion;
}

async function refreshDailyReport() {
  const requestAuthTransitionId = authTransitionId;
  setRefreshButtonBusy(true);
  setReportNotice("");
  document.querySelector("#refresh-progress-list").replaceChildren();
  const date = currentUtcDate();
  updateReportDate(date);
  const progressState = { current: 0, total: 0, successful: 0, failed: 0 };
  setProgressMessage("Starting Gmail refresh", 0, 0);

  try {
    const headers = await makeApiHeaders("text/event-stream");
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    const response = await fetch(
      `${apiBaseUrl}/daily-report/stream?date=${encodeURIComponent(date)}`,
      {
        headers,
        cache: "no-store",
        credentials: "same-origin",
      },
    );
    if (requestAuthTransitionId !== authTransitionId) {
      await response.body?.cancel();
      return;
    }
    if (!response.ok) {
      let message = "";
      try {
        const payload = await response.json();
        message = typeof payload.detail === "string" ? payload.detail : "";
      } catch (error) {
        if (!(error instanceof SyntaxError)) {
          throw error;
        }
      }
      throw new ReportApiError(
        message || `The report service returned ${response.status}.`,
        response.status,
      );
    }
    if (
      !(response.headers.get("content-type") || "").startsWith("text/event-stream")
    ) {
      throw new TypeError("The report service did not return an event stream.");
    }
    const completion = await consumeReportStream(response, (event) => {
      if (requestAuthTransitionId === authTransitionId) {
        handleReportEvent(event, progressState);
      }
    });
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    await loadSavedDailyReport(date, false);
    const partial =
      completion.status === "partial" || completion.failed > 0;
    setProgressMessage(
      partial ? "Refresh completed with some failures" : "Refresh complete",
      completion.successful + completion.failed,
      completion.successful + completion.failed,
    );
    document.querySelector("#refresh-progress-current").textContent =
      partial
        ? `${completion.failed} email${completion.failed === 1 ? "" : "s"} could not be analyzed. Successful analyses are shown.`
        : `${completion.successful} email${completion.successful === 1 ? "" : "s"} analyzed.`;
    setReportNotice(
      partial
        ? `Refresh finished with ${completion.failed} email analysis failure${completion.failed === 1 ? "" : "s"}. Successful results are shown below.`
        : "Your inbox report is up to date.",
      partial ? "warning" : "success",
    );
  } catch (error) {
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    setReportNotice(describeApiError(error, "refresh"), "error");
    document.querySelector("#refresh-progress-title").textContent =
      "Refresh could not be completed";
    document.querySelector("#refresh-progress-current").textContent =
      describeApiError(error, "refresh");
  } finally {
    if (requestAuthTransitionId === authTransitionId) {
      setRefreshButtonBusy(false);
    }
  }
}

function formatHistoryDate(value) {
  const date = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) {
    throw new TypeError("The history service returned an invalid report date.");
  }
  return new Intl.DateTimeFormat("en", {
    dateStyle: "full",
    timeZone: "UTC",
  }).format(date);
}

function renderHistoryNotice(container, message, retry) {
  container.replaceChildren(makeEmptyState(message));
  if (retry) {
    const button = makeElement("button", "button button-secondary history-retry", "Try again");
    button.type = "button";
    button.addEventListener("click", retry);
    container.append(button);
  }
}

function makeHistorySection(title, items, emptyMessage, renderItem) {
  const section = makeElement("section", "content-card");
  const heading = makeElement("div", "card-heading");
  const headingCopy = makeElement("div");
  headingCopy.append(
    makeElement("p", "card-overline", "SAVED HIGHLIGHTS"),
    makeElement("h2", "", title),
  );
  heading.append(
    headingCopy,
    makeElement("span", "count-chip", items.length),
  );
  section.append(heading);
  const list = makeElement("div", "report-list");
  if (!items.length) {
    list.append(makeEmptyState(emptyMessage));
  } else {
    items.forEach((item) => list.append(renderItem(item)));
  }
  section.append(list);
  return section;
}

function renderHistoryDetail(record) {
  if (
    !record ||
    typeof record !== "object" ||
    !/^\d{4}-\d{2}-\d{2}$/.test(record.date) ||
    !["completed", "partial"].includes(record.status) ||
    !Number.isInteger(record.total_emails) ||
    record.total_emails < 0 ||
    !record.report ||
    typeof record.report !== "object" ||
    Array.isArray(record.report)
  ) {
    throw new TypeError("The history service returned an invalid saved report.");
  }

  const report = record.report;
  const important = getReportList(report, "important_updates");
  const priority = getReportList(report, "priority_emails");
  const actions = getReportList(report, "action_items");
  const deadlines = getReportList(report, "deadlines");
  const events = getReportList(report, "events");
  const sections = { important, priority, actions, deadlines, events };
  Object.entries(sections).forEach(([key, items]) => {
    items.forEach((item) => {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        throw new TypeError(`The history report's ${key} list is invalid.`);
      }
    });
  });

  const wrapper = makeElement("div", "history-report-detail");
  const header = makeElement("header", "history-detail-header");
  const copy = makeElement("div");
  copy.append(
    makeElement("p", "card-overline", "SAVED DAILY REPORT"),
    makeElement("h2", "", formatHistoryDate(record.date)),
    makeElement(
      "p",
      "",
      `${record.total_emails} email${record.total_emails === 1 ? "" : "s"} analyzed`,
    ),
  );
  const status = makeElement(
    "span",
    `priority-badge history-status-badge is-${record.status}`,
    record.status,
  );
  header.append(copy, status);
  wrapper.append(header);

  const historyGrid = makeElement("div", "history-report-grid");
  historyGrid.append(
    makeHistorySection(
      "Important updates",
      important,
      "No important updates were saved.",
      (item) =>
        makeReportItem({
          title: "Important update",
          copy: item.summary,
          item,
        }),
    ),
    makeHistorySection(
      "Priority emails",
      priority,
      "No priority emails were saved.",
      (item) =>
        makeReportItem({
          title: "Priority email",
          copy: item.summary,
          item,
          priority: String(item.priority || "medium").toLowerCase(),
        }),
    ),
    makeHistorySection(
      "Action items",
      actions,
      "No action items were saved.",
      (item) =>
        makeReportItem({
          title: item.task || "Untitled task",
          copy: item.deadline ? `Due: ${item.deadline}` : "",
          item,
          dateDetails: item.structured_deadline,
        }),
    ),
    makeHistorySection(
      "Deadlines",
      deadlines,
      "No deadlines were saved.",
      (item) =>
        makeReportItem({
          title: item.deadline || "Date unspecified",
          item,
          dateDetails: item.date_details,
        }),
    ),
    makeHistorySection(
      "Upcoming events",
      events,
      "No upcoming events were saved.",
      (item) =>
        makeReportItem({
          title: item.event || "Unspecified event",
          item,
          dateDetails: item.date_details,
        }),
    ),
  );
  wrapper.append(historyGrid);
  return wrapper;
}

async function loadHistoryDetail(date, selectedButton) {
  const requestId = ++historyDetailRequestId;
  historyDetail.setAttribute("aria-busy", "true");
  historyDetail.replaceChildren(
    makeElement(
      "div",
      "content-card history-placeholder",
      "Loading saved report…",
    ),
  );
  document
    .querySelectorAll(".history-report-button")
    .forEach((button) => button.classList.toggle("is-selected", button === selectedButton));

  try {
    const record = await apiJson(
      `/daily-report/history/${encodeURIComponent(date)}`,
    );
    if (requestId !== historyDetailRequestId) {
      return;
    }
    if (record.date !== date) {
      throw new TypeError("The history service returned a different report date.");
    }
    historyDetail.replaceChildren(renderHistoryDetail(record));
  } catch (error) {
    if (requestId !== historyDetailRequestId) {
      return;
    }
    const message = describeApiError(error, "history detail");
    historyDetail.replaceChildren(makeEmptyState(message));
  } finally {
    if (requestId === historyDetailRequestId) {
      historyDetail.setAttribute("aria-busy", "false");
    }
  }
}

async function loadReportHistory() {
  const requestId = ++historyListRequestId;
  historyList.setAttribute("aria-busy", "true");
  renderHistoryNotice(historyList, "Loading saved reports…");
  try {
    const payload = await apiJson("/daily-report/history");
    if (requestId !== historyListRequestId) {
      return;
    }
    if (
      !Array.isArray(payload.reports) ||
      payload.reports.some(
        (report) =>
          !report ||
          typeof report !== "object" ||
          !/^\d{4}-\d{2}-\d{2}$/.test(report.date) ||
          !["completed", "partial"].includes(report.status) ||
          !Number.isInteger(report.total_emails) ||
          report.total_emails < 0,
      )
    ) {
      throw new TypeError("The history service returned an invalid report list.");
    }
    historyList.replaceChildren();
    if (!payload.reports.length) {
      historyList.append(
        makeEmptyState(
          "No saved reports yet.",
          "Completed briefings from the last seven UTC days will appear here.",
        ),
      );
      historyDetail.replaceChildren(
        makeElement(
          "div",
          "content-card history-placeholder",
          "Your saved report details will appear here.",
        ),
      );
      return;
    }

    let firstButton = null;
    payload.reports.forEach((report, index) => {
      const button = makeElement("button", "history-report-button");
      button.type = "button";
      button.setAttribute(
        "aria-label",
        `${formatHistoryDate(report.date)}, ${report.status}, ${report.total_emails} emails`,
      );
      button.append(
        makeElement("span", "history-report-date", formatHistoryDate(report.date)),
        makeElement(
          "span",
          "history-report-count",
          `${report.total_emails} email${report.total_emails === 1 ? "" : "s"}`,
        ),
        makeElement(
          "span",
          `priority-badge history-status-badge is-${report.status}`,
          report.status,
        ),
      );
      button.addEventListener("click", () =>
        loadHistoryDetail(report.date, button),
      );
      historyList.append(button);
      if (index === 0) {
        firstButton = button;
      }
    });
    await loadHistoryDetail(payload.reports[0].date, firstButton);
  } catch (error) {
    if (requestId !== historyListRequestId) {
      return;
    }
    renderHistoryNotice(
      historyList,
      describeApiError(error, "history"),
      loadReportHistory,
    );
    historyDetail.replaceChildren();
  } finally {
    if (requestId === historyListRequestId) {
      historyList.setAttribute("aria-busy", "false");
    }
  }
}

function setAuthError(message, canRetry) {
  authError.textContent = message || "";
  authError.hidden = !message;
  authRetry.hidden = !canRetry;
}

function showWorkspace(isSignedIn) {
  appLoading.hidden = true;
  authGate.hidden = isSignedIn;
  workspaceShell.hidden = !isSignedIn;
  document.querySelector("#main-content").hidden = !isSignedIn;
  primaryNavigation.hidden = !isSignedIn;
  landingNavigation.hidden = isSignedIn;
  mobileMenuButton.hidden = !isSignedIn;
  accountControls.hidden = !isSignedIn;
  clerkUserButton.hidden = !isSignedIn || frontendConfig?.auth_mode !== "clerk";
  document.querySelector(".skip-link").href = isSignedIn
    ? "#main-content"
    : "#about";
  if (!isSignedIn) {
    setAccountMenuOpen(false);
    gmailSettings.hidden = true;
  }
}

function clearPrivateViews() {
  authTransitionId += 1;
  historyListRequestId += 1;
  historyDetailRequestId += 1;
  emailAssistantForm.reset();
  emailAssistantAnswer.textContent = "";
  emailAssistantAnswer.className = "email-assistant-answer";
  emailAssistantAnswer.hidden = true;
  emailAssistantSubmit.disabled = false;
  emailAssistantSubmit.removeAttribute("aria-busy");
  setRefreshButtonBusy(false);
  renderDailyReport({
    date: currentUtcDate(),
    total_emails: 0,
    emails: [],
    report: {
      total_emails: 0,
      important_updates: [],
      action_items: [],
      deadlines: [],
      events: [],
      priority_emails: [],
    },
  });
  setReportNotice("");
  refreshProgress.hidden = true;
  historyList.replaceChildren(makeEmptyState("Sign in to view saved reports."));
  historyDetail.replaceChildren(
    makeElement(
      "div",
      "content-card history-placeholder",
      "Select a saved report to view its details.",
    ),
  );
  gmailStatusChip.textContent = "Not connected";
  gmailStatusChip.className = "gmail-status-chip";
  gmailStatusMessage.textContent = "";
  gmailConnectLink.hidden = true;
  gmailDisconnectButton.hidden = true;
}

function setGmailStatus(message, tone = "") {
  gmailStatusChip.textContent = message;
  gmailStatusChip.className = "gmail-status-chip";
  if (tone) {
    gmailStatusChip.classList.add(`is-${tone}`);
  }
}

function buildAccountPortalUrl() {
  const profileUrl = new URL(frontendConfig.clerk.user_profile_url);
  if (
    profileUrl.protocol !== "https:" ||
    profileUrl.pathname.replace(/\/+$/, "") !== "/user" ||
    profileUrl.search ||
    profileUrl.hash ||
    profileUrl.username ||
    profileUrl.password
  ) {
    throw new TypeError("The Clerk account portal URL is invalid.");
  }

  const currentOrigin = window.location.origin;
  const allowedOrigins = frontendConfig.clerk.authorized_parties.map(
    (origin) => new URL(origin).origin,
  );
  if (!allowedOrigins.includes(currentOrigin)) {
    throw new TypeError(
      "This application URL is missing from CLERK_AUTHORIZED_PARTIES.",
    );
  }
  profileUrl.searchParams.set("redirect_url", `${currentOrigin}/`);
  return profileUrl.toString();
}

function validateGmailStatus(payload) {
  if (
    !payload ||
    typeof payload.connected !== "boolean" ||
    typeof payload.requires_reconnect !== "boolean" ||
    !Array.isArray(payload.granted_scopes) ||
    payload.granted_scopes.some((scope) => typeof scope !== "string") ||
    !Array.isArray(payload.required_scopes) ||
    payload.required_scopes.some((scope) => typeof scope !== "string")
  ) {
    throw new TypeError("The Gmail service returned an invalid connection status.");
  }
  return payload;
}

async function loadGmailStatus() {
  const requestAuthTransitionId = authTransitionId;
  gmailSettings.hidden = false;
  setGmailStatus("Checking…");
  gmailStatusMessage.textContent = "Checking your Google connection.";
  gmailConnectLink.hidden = true;
  gmailDisconnectButton.hidden = true;

  try {
    const status = validateGmailStatus(
      await apiJson("/gmail/authorization"),
    );
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    if (status.connected) {
      setGmailStatus("Connected", "connected");
      gmailStatusMessage.textContent = "Gmail is connected with read access.";
      gmailDisconnectButton.hidden = false;
    } else {
      const portalUrl = buildAccountPortalUrl();
      gmailConnectLink.href = portalUrl;
      gmailConnectLink.textContent = status.requires_reconnect
        ? "Reconnect Google"
        : "Connect Google";
      gmailConnectLink.hidden = false;
      setGmailStatus(
        status.requires_reconnect ? "Reconnect required" : "Not connected",
        "warning",
      );
      gmailStatusMessage.textContent = status.requires_reconnect
        ? "Reconnect Google and grant Gmail read access to continue."
        : "Connect a Google account to create email reports.";
    }
  } catch (error) {
    if (requestAuthTransitionId !== authTransitionId) {
      return;
    }
    setGmailStatus("Unavailable", "error");
    gmailStatusMessage.textContent = describeApiError(error, "Gmail connection");
    if (error instanceof ReportApiError && error.status === 401) {
      setReportNotice(gmailStatusMessage.textContent, "error");
    }
  }
}

async function disconnectGmail() {
  if (
    typeof window.confirm === "function" &&
    !window.confirm("Disconnect the Google account linked to this assistant?")
  ) {
    return;
  }
  gmailDisconnectButton.disabled = true;
  try {
    const response = await apiRequest("/gmail/authorization", {
      method: "DELETE",
    });
    const payload = await response.json();
    if (!payload || typeof payload.disconnected !== "boolean") {
      throw new TypeError("The Gmail service returned an invalid disconnect response.");
    }
    await loadGmailStatus();
    setReportNotice(
      payload.disconnected
        ? "Your Google account has been disconnected."
        : "There was no Google account connected.",
      payload.disconnected ? "success" : "",
    );
  } catch (error) {
    setGmailStatus("Could not disconnect", "error");
    setReportNotice(describeApiError(error, "Gmail disconnect"), "error");
  } finally {
    gmailDisconnectButton.disabled = false;
  }
}

function getClerkDomain(publishableKey) {
  if (!/^pk_(test|live)_[A-Za-z0-9_=-]+$/.test(publishableKey)) {
    throw new TypeError("The Clerk publishable key is invalid.");
  }
  let domain;
  try {
    domain = atob(publishableKey.split("_")[2]).replace(/\$$/, "").toLowerCase();
  } catch (error) {
    if (error instanceof DOMException) {
      throw new TypeError("The Clerk publishable key contains an invalid domain.");
    }
    throw error;
  }
  if (
    !domain ||
    domain.startsWith(".") ||
    domain.endsWith(".") ||
    domain.includes("..") ||
    !/^[a-z0-9.-]+$/.test(domain)
  ) {
    throw new TypeError("The Clerk publishable key contains an invalid domain.");
  }
  return domain;
}

const clerkScriptLoads = new Map();
function loadClerkScript(src, publishableKey) {
  if (clerkScriptLoads.has(src)) {
    return clerkScriptLoads.get(src);
  }
  const promise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    script.crossOrigin = "anonymous";
    if (publishableKey) {
      script.dataset.clerkPublishableKey = publishableKey;
    }
    script.addEventListener("load", resolve, { once: true });
    script.addEventListener(
      "error",
      () => {
        script.remove();
        reject(new Error("Clerk sign-in could not be loaded. Check your connection."));
      },
      { once: true },
    );
    document.head.append(script);
  }).catch((error) => {
    clerkScriptLoads.delete(src);
    throw error;
  });
  clerkScriptLoads.set(src, promise);
  return promise;
}

function mountClerkUserButton() {
  if (!clerkInstance || userButtonMounted) {
    return;
  }
  clerkInstance.mountUserButton(clerkUserButton);
  userButtonMounted = true;
}

function setAccountMenuOpen(isOpen) {
  accountMenuTrigger.setAttribute("aria-expanded", String(isOpen));
  accountMenuTrigger.setAttribute(
    "aria-label",
    isOpen ? "Close account menu" : "Open account menu",
  );
  accountMenuPanel.hidden = !isOpen;
}

async function loadCurrentViewData() {
  if (window.location.hash.slice(1) === "history") {
    await loadReportHistory();
    return;
  }
  await loadSavedDailyReport().catch((error) => {
    console.error("Could not load saved daily report.", error);
  });
}

async function handleClerkState(state) {
  const session =
    state.session === undefined ? clerkInstance.session : state.session;
  const user = state.user === undefined ? clerkInstance.user : state.user;
  if (session === undefined || user === undefined) {
    return;
  }

  if (!session || !user) {
    if (activeClerkUserId !== null) {
      clearPrivateViews();
    }
    activeClerkUserId = null;
    window.emailAssistantAuth = null;
    showWorkspace(false);
    return;
  }

  window.emailAssistantAuth = {
    getToken: async () => {
      const activeSession = clerkInstance?.session;
      if (!activeSession) {
        return null;
      }
      const template = frontendConfig.clerk.jwt_template;
      return template
        ? activeSession.getToken({ template })
        : activeSession.getToken();
    },
  };
  showWorkspace(true);
  mountClerkUserButton();
  if (activeClerkUserId === user.id) {
    return;
  }

  activeClerkUserId = user.id;
  setAuthError("", false);
  clearPrivateViews();
  await Promise.all([
    loadCurrentViewData(),
    loadGmailStatus(),
  ]);
}

async function startClerkAuthentication(config) {
  if (
    !config ||
    typeof config.publishable_key !== "string" ||
    typeof config.user_profile_url !== "string" ||
    !Array.isArray(config.authorized_parties) ||
    config.authorized_parties.some((origin) => typeof origin !== "string") ||
    (config.jwt_template !== null &&
      config.jwt_template !== undefined &&
      typeof config.jwt_template !== "string")
  ) {
    throw new TypeError("The Clerk frontend configuration is incomplete.");
  }
  frontendConfig.clerk = config;

  const domain = getClerkDomain(config.publishable_key);
  await loadClerkScript(
    `https://${domain}/npm/@clerk/ui@1/dist/ui.browser.js`,
  );
  await loadClerkScript(
    `https://${domain}/npm/@clerk/clerk-js@6/dist/clerk.browser.js`,
    config.publishable_key,
  );
  if (
    !window.Clerk ||
    typeof window.Clerk.load !== "function" ||
    !window.__internal_ClerkUICtor
  ) {
    throw new Error("Clerk sign-in could not be initialized.");
  }

  const instance = window.Clerk;
  await instance.load({
    ui: { ClerkUI: window.__internal_ClerkUICtor },
  });
  clerkInstance = instance;
  clerkInstance.addListener((state) => {
    void handleClerkState(state).catch((error) => {
      activeClerkUserId = null;
      window.emailAssistantAuth = null;
      clearPrivateViews();
      showWorkspace(false);
      setAuthError(
        error instanceof Error ? error.message : "Sign-in could not be completed.",
        true,
      );
    });
  });
  await handleClerkState({
    session: clerkInstance.session,
    user: clerkInstance.user,
  });
}

async function initializeFrontend() {
  appLoading.hidden = false;
  authGate.hidden = true;
  landingNavigation.hidden = true;
  workspaceShell.hidden = true;
  document.querySelector("#main-content").hidden = true;
  primaryNavigation.hidden = true;
  mobileMenuButton.hidden = true;
  accountControls.hidden = true;
  setAuthError("", false);

  try {
    frontendConfig = await apiJson("/frontend-config");
    if (!["development", "clerk"].includes(frontendConfig.auth_mode)) {
      throw new TypeError("The frontend configuration returned an invalid auth mode.");
    }
    setActiveView(window.location.hash.slice(1) === "history" ? "history" : "daily-report");

    if (frontendConfig.auth_mode === "development") {
      window.emailAssistantAuth = null;
      showWorkspace(true);
      gmailSettings.hidden = true;
      await loadCurrentViewData();
      return;
    }

    if (clerkInstance) {
      await handleClerkState({
        session: clerkInstance.session,
        user: clerkInstance.user,
      });
      return;
    }

    await startClerkAuthentication(frontendConfig.clerk);
  } catch (error) {
    appLoading.hidden = true;
    authGate.hidden = false;
    landingNavigation.hidden = false;
    workspaceShell.hidden = true;
    document.querySelector("#main-content").hidden = true;
    primaryNavigation.hidden = true;
    mobileMenuButton.hidden = true;
    accountControls.hidden = true;
    setAuthError(describeApiError(error, "authentication setup"), true);
  }
}

function updateReportDate(selectedDate) {
  const date = selectedDate
    ? new Date(`${selectedDate}T00:00:00Z`)
    : new Date(
        Date.UTC(
          new Date().getUTCFullYear(),
          new Date().getUTCMonth(),
          new Date().getUTCDate(),
        ),
      );
  if (Number.isNaN(date.getTime())) {
    throw new TypeError("The report date must be a valid ISO date.");
  }

  reportDate.dateTime = date.toISOString().slice(0, 10);
  reportDate.textContent = new Intl.DateTimeFormat("en", {
    dateStyle: "long",
    timeZone: "UTC",
  }).format(date);
}

function setActiveView(viewId) {
  const showHistory = viewId === "history";
  dailyReportView.hidden = showHistory;
  historyView.hidden = !showHistory;

  navigationLinks.forEach((link) => {
    const active = link.hash === `#${viewId}`;
    link.classList.toggle("is-active", active);
    if (active) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });

  primaryNavigation.classList.remove("is-open");
  mobileMenuButton.setAttribute("aria-expanded", "false");
  mobileMenuButton.setAttribute("aria-label", "Open navigation");
}

function getReportList(report, key) {
  const value = report[key];
  if (value === undefined || value === null) {
    return [];
  }
  if (!Array.isArray(value)) {
    throw new TypeError(`The report field '${key}' must be an array.`);
  }
  return value;
}

function makeElement(tagName, className, text) {
  const element = document.createElement(tagName);
  if (className) {
    element.className = className;
  }
  if (text !== undefined && text !== null) {
    element.textContent = String(text);
  }
  return element;
}

function makeEmptyState(message, detail = "") {
  const state = makeElement("div", "empty-state");
  state.append(makeElement("p", "", message));
  if (detail) {
    state.append(makeElement("span", "", detail));
  }
  return state;
}

function makeEmailReferences(container, item) {
  if (typeof item.email_id !== "string" || !item.email_id) {
    return;
  }
  const reference = makeElement("div", "email-reference");
  const link = makeElement("a", "email-reference-link", "Open email");
  link.href = `https://mail.google.com/mail/u/0/#all/${encodeURIComponent(item.email_id)}`;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  reference.append(link);
  container.append(reference);
}

function makeDateDetails(container, details) {
  if (!details || typeof details !== "object" || Array.isArray(details)) {
    return;
  }

  const rows = [];
  if (details.resolution_status) {
    const resolvedDate = details.normalized_datetime || details.normalized_date;
    rows.push({
      className:
        details.resolution_status === "resolved"
          ? "date-resolution is-resolved"
          : "date-resolution",
      text: resolvedDate
        ? `Resolved · ${resolvedDate}${details.timezone ? ` · ${details.timezone}` : ""}`
        : `Date ${details.resolution_status}`,
    });
  }
  if (details.original_phrase) {
    rows.push({ className: "", text: `Mentioned as: ${details.original_phrase}` });
  }
  if (details.evidence) {
    rows.push({ className: "", text: `Evidence: ${details.evidence}` });
  }
  if (!rows.length) {
    return;
  }

  const dateDetails = makeElement("div", "date-details");
  rows.forEach(({ className, text }) => {
    dateDetails.append(makeElement("span", className, text));
  });
  container.append(dateDetails);
}

function makeReportItem({
  title,
  copy,
  item,
  priority,
  dateDetails,
}) {
  const article = makeElement("article", "report-item");
  const top = makeElement("div", "report-item-top");
  top.append(makeElement("h3", "report-item-title", title || "No details available"));
  if (priority) {
    const validPriority = ["high", "medium", "low"].includes(priority)
      ? priority
      : "medium";
    top.append(
      makeElement(
        "span",
        `priority-badge priority-${validPriority}`,
        `${validPriority} priority`,
      ),
    );
  }
  article.append(top);
  if (copy) {
    article.append(makeElement("p", "report-item-copy", copy));
  }
  makeEmailReferences(article, item);
  makeDateDetails(article, dateDetails);
  return article;
}

function renderList(container, countElement, items, emptyMessage, renderItem) {
  container.replaceChildren();
  countElement.textContent = String(items.length);
  if (!items.length) {
    container.append(makeEmptyState(emptyMessage));
    return;
  }
  items.forEach((item, index) => {
    container.append(renderItem(item, index));
  });
}

function makeScheduleGroup(title, items, emptyMessage, renderItem) {
  const group = makeElement("div", "schedule-group");
  group.append(makeElement("h3", "report-subheading", title));
  if (!items.length) {
    group.append(makeEmptyState(emptyMessage));
    return group;
  }
  items.forEach((item) => group.append(renderItem(item)));
  return group;
}

function updateOpenActionMetric() {
  const checkboxes = document.querySelectorAll(".action-item-checkbox");
  const openActions = Array.from(checkboxes).filter(
    (checkbox) => !checkbox.checked,
  ).length;
  document.querySelector("#metric-actions").textContent = String(openActions);
}

function makeActionItem(item) {
  const article = makeElement("article", "report-item");
  const label = makeElement("label", "action-item-label");
  const checkbox = makeElement("input", "action-item-checkbox");
  checkbox.type = "checkbox";
  checkbox.setAttribute("aria-label", item.task || "Complete action item");

  const content = makeElement("span", "action-item-content");
  content.append(
    makeElement("span", "report-item-title", item.task || "Untitled task"),
  );
  label.append(checkbox, content);
  const state = makeElement("span", "action-item-state", "To do");
  label.append(state);
  article.append(label);
  if (item.deadline) {
    article.append(makeElement("p", "report-item-copy", `Due: ${item.deadline}`));
  }
  makeEmailReferences(article, item);
  makeDateDetails(article, item.structured_deadline);

  checkbox.addEventListener("change", () => {
    label.classList.toggle("is-complete", checkbox.checked);
    state.textContent = checkbox.checked ? "Completed" : "To do";
    updateOpenActionMetric();
  });
  return article;
}

function renderSchedule(deadlines, events) {
  const container = document.querySelector("#dates-list");
  const count = document.querySelector("#count-dates");
  container.replaceChildren();
  count.textContent = String(deadlines.length + events.length);
  if (!deadlines.length && !events.length) {
    container.append(makeEmptyState("No deadlines or upcoming events were found."));
    return;
  }

  container.append(
    makeScheduleGroup(
      "Deadlines",
      deadlines,
      "No deadlines found.",
      (item) =>
        makeReportItem({
          title: item.deadline || "Date unspecified",
          item,
          dateDetails: item.date_details,
        }),
    ),
    makeScheduleGroup(
      "Upcoming events",
      events,
      "No upcoming events found.",
      (item) =>
        makeReportItem({
          title: item.event || "Unspecified event",
          item,
          dateDetails: item.date_details,
        }),
    ),
  );
}

function renderAnalyzedEmails(container, emails) {
  container.replaceChildren();
  if (!emails.length) {
    const empty = makeElement("div", "analyzed-placeholder");
    empty.append(
      makeElement(
        "p",
        "",
        "No saved email analyses are available for this report date.",
      ),
    );
    container.append(empty);
    return;
  }

  emails.forEach(({ email, analysis }) => {
    const item = makeElement("article", "report-item");
    const header = makeElement("div", "analyzed-email-header");
    const subject = makeElement(
      "h3",
      "report-item-title",
      email.subject || "Email",
    );
    header.append(subject);
    if (analysis.priority) {
      const priority = ["high", "medium", "low"].includes(analysis.priority)
        ? analysis.priority
        : "medium";
      header.append(
        makeElement("span", `priority-badge priority-${priority}`, `${priority} priority`),
      );
    }
    item.append(header);
    makeEmailReferences(item, { email_id: email.email_id });
    if (analysis.summary) {
      item.append(makeElement("p", "analyzed-section-label", "Summary"));
      item.append(makeElement("p", "report-item-copy", analysis.summary));
    }
    const actionItems = Array.isArray(analysis.action_items)
      ? analysis.action_items
      : [];
    if (actionItems.length) {
      item.append(makeElement("p", "analyzed-section-label", "Action items"));
      const actions = makeElement("ul", "analyzed-action-list");
      actionItems.forEach((action) => {
        const task = typeof action === "string" ? action : action.task;
        if (task) {
          actions.append(makeElement("li", "", task));
        }
      });
      if (actions.childElementCount) {
        item.append(actions);
      }
    }
    container.append(item);
  });
}

function renderDailyReport(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new TypeError("The saved report response must be an object.");
  }
  const report = payload.report || payload;
  if (!report || typeof report !== "object" || Array.isArray(report)) {
    throw new TypeError("The saved report response is missing report data.");
  }
  const emails = payload.emails ?? [];
  if (!Array.isArray(emails)) {
    throw new TypeError("The saved report email list must be an array.");
  }
  const totalEmails = report.total_emails;
  if (!Number.isInteger(totalEmails) || totalEmails < 0) {
    throw new TypeError("The report total_emails field must be a non-negative integer.");
  }
  if (payload.total_emails !== undefined && payload.total_emails !== totalEmails) {
    throw new TypeError("The saved report returned inconsistent email counts.");
  }
  if (payload.emails !== undefined && emails.length !== totalEmails) {
    throw new TypeError("The saved report email list does not match its total.");
  }

  const emailMap = new Map(
    emails
      .filter((record) => record?.email && typeof record.email.email_id === "string")
      .map((record) => [record.email.email_id, record.email]),
  );
  const important = getReportList(report, "important_updates");
  const actions = getReportList(report, "action_items");
  const deadlines = getReportList(report, "deadlines");
  const events = getReportList(report, "events");
  const priorityEmails = getReportList(report, "priority_emails");
  const reportLists = {
    important_updates: important,
    action_items: actions,
    deadlines,
    events,
    priority_emails: priorityEmails,
  };
  Object.entries(reportLists).forEach(([key, items]) => {
    items.forEach((item) => {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        throw new TypeError(`The report field '${key}' contains an invalid item.`);
      }
    });
  });
  emails.forEach((record) => {
    if (
      !record ||
      typeof record !== "object" ||
      !record.email ||
      typeof record.email !== "object" ||
      Array.isArray(record.email) ||
      !record.analysis ||
      typeof record.analysis !== "object" ||
      Array.isArray(record.analysis) ||
      typeof record.email.email_id !== "string"
    ) {
      throw new TypeError("The saved report contains an invalid email record.");
    }
  });
  const urgent = priorityEmails.filter(
    (item) => String(item.priority || "medium").toLowerCase() === "high",
  );
  const attentionItems = urgent.length ? urgent : priorityEmails.slice(0, 3);

  updateReportDate(payload.date);
  document.querySelector("#metric-emails").textContent = String(totalEmails);
  document.querySelector("#metric-priority").textContent = String(priorityEmails.length);
  document.querySelector("#metric-actions").textContent = String(actions.length);
  document.querySelector("#metric-events").textContent = String(events.length);

  renderList(
    document.querySelector("#important-updates-list"),
    document.querySelector("#count-important"),
    important,
    "No additional important updates were found.",
    (item) =>
      makeReportItem({
        title: emailMap.get(item.email_id)?.subject || "Important update",
        copy: item.summary,
        item,
      }),
  );
  renderList(
    document.querySelector("#priority-list"),
    document.querySelector("#count-priority"),
    attentionItems,
    "No priority emails were identified. Your inbox looks clear.",
    (item) =>
      makeReportItem({
        title: emailMap.get(item.email_id)?.subject || "Priority email",
        copy: item.summary,
        item,
        priority: String(item.priority || "medium").toLowerCase(),
      }),
  );
  renderList(
    document.querySelector("#all-priority-list"),
    document.querySelector("#count-all-priority"),
    priorityEmails,
    "No priority emails were identified.",
    (item) =>
      makeReportItem({
        title: emailMap.get(item.email_id)?.subject || "Priority email",
        copy: item.summary,
        item,
        priority: String(item.priority || "medium").toLowerCase(),
      }),
  );
  renderList(
    document.querySelector("#actions-list"),
    document.querySelector("#count-actions"),
    actions,
    "No action items were identified in this report.",
    (item) => makeActionItem(item),
  );
  renderSchedule(deadlines, events);
  renderAnalyzedEmails(
    document.querySelector("#analyzed-emails-list"),
    emails,
  );
  updateOpenActionMetric();
}

refreshButton.addEventListener("click", () => {
  void refreshDailyReport();
});

emailAssistantForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const question = emailAssistantQuestion.value.trim();
  if (question) {
    void askEmailAssistant(question);
  }
});

gmailRefreshStatusButton.addEventListener("click", () => {
  void loadGmailStatus();
});

gmailDisconnectButton.addEventListener("click", () => {
  void disconnectGmail();
});

authRetry.addEventListener("click", () => {
  void initializeFrontend();
});

async function openClerkFlow(flow) {
  setAuthError("", false);
  if (!clerkInstance || typeof clerkInstance[flow] !== "function") {
    setAuthError("Sign-in is still loading. Please try again shortly.", true);
    return;
  }

  const buttons = [googleSignInButton, emailSignUpButton, navSignInButton];
  buttons.forEach((button) => {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  });
  try {
    await clerkInstance[flow]();
  } catch (error) {
    console.error("Could not open the Clerk authentication flow.", error);
    setAuthError("Could not open secure sign-in. Please try again.", true);
  } finally {
    buttons.forEach((button) => {
      button.disabled = false;
      button.removeAttribute("aria-busy");
    });
  }
}

googleSignInButton.addEventListener("click", () => {
  void openClerkFlow("openSignIn");
});

navSignInButton.addEventListener("click", () => {
  void openClerkFlow("openSignIn");
});

emailSignUpButton.addEventListener("click", () => {
  void openClerkFlow("openSignUp");
});

accountMenuTrigger.addEventListener("click", () => {
  const isOpen = accountMenuTrigger.getAttribute("aria-expanded") === "true";
  setAccountMenuOpen(!isOpen);
});

document.addEventListener("click", (event) => {
  if (!accountMenu.contains(event.target)) {
    setAccountMenuOpen(false);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && accountMenuTrigger.getAttribute("aria-expanded") === "true") {
    setAccountMenuOpen(false);
    accountMenuTrigger.focus();
  }
});

mobileMenuButton.addEventListener("click", () => {
  const isOpen = mobileMenuButton.getAttribute("aria-expanded") === "true";
  mobileMenuButton.setAttribute("aria-expanded", String(!isOpen));
  mobileMenuButton.setAttribute(
    "aria-label",
    isOpen ? "Open navigation" : "Close navigation",
  );
  primaryNavigation.classList.toggle("is-open", !isOpen);
});

navigationLinks.forEach((link) => {
  link.addEventListener("click", (event) => {
    event.preventDefault();
    const viewId = link.hash.slice(1);
    setActiveView(viewId);
    history.replaceState(null, "", `#${viewId}`);
    if (viewId === "history") {
      void loadReportHistory();
    } else {
      void loadSavedDailyReport();
    }
  });
});

window.addEventListener("hashchange", () => {
  const viewId = window.location.hash.slice(1);
  setActiveView(viewId === "history" ? "history" : "daily-report");
  if (viewId === "history") {
    void loadReportHistory();
  } else {
    void loadSavedDailyReport();
  }
});

window.emailAssistantDashboard = Object.freeze({ renderDailyReport });

void initializeFrontend();
