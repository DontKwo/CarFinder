(function () {
  "use strict";

    const queue = { running: false, active: null, queued: [], watching: [], results: {} };
    const state = {
    account: { connected: false, email: "", provider: "" },
    contact: {
      first_name: "",
      last_name: "",
      email: "",
      phone: "",
      home_zip: "",
      omit_phone_in_text: false,
      phone_only_if_required: false,
    },
    drafts: [],
    formPreviews: {},
    inspectStatus: { running: false, total: 0, done: 0, active: null },
    negotiation: null,
    liveFeedback: false,
    queue: queue,
    pollTimer: null,
    seenResultTimes: {},
    submitNotes: {},
    closingConfirmed: false,
    pendingCloseAction: "done",
    pendingCloseButton: null,
    selectedIndex: 0,
    dirty: false,
    busy: false,
    loadingDrafts: true,
    checkingReplies: false,
    sendSelection: [],
    sendSingle: false,
    sendItems: {},
    updatingAttachments: false,
    initializedDrawer: false,
  };

  function createNode(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(function (pair) {
        const attrName = pair[0];
        const attrValue = pair[1];
        if (attrValue === undefined || attrValue === null) return;
        if (attrName === "text") {
          node.textContent = String(attrValue);
        } else if (attrName === "hidden") {
          node.hidden = Boolean(attrValue);
        } else {
          node.setAttribute(attrName, String(attrValue));
        }
      });
    }
    if (Array.isArray(children)) {
      children.forEach(function (child) {
        if (typeof child === "string") {
          node.appendChild(document.createTextNode(child));
        } else if (child) {
          node.appendChild(child);
        }
      });
    }
    return node;
  }

  function makeButton(id, label, tooltip, className, frequency, btnType) {
    return createNode("button", {
      type: btnType || "button",
      id: id,
      class: className || "",
      title: tooltip || label,
      "data-frequency": frequency || "frequent",
      "data-pulse": "idle",
      text: label,
    });
  }

  function buildShell() {
    const root = document.getElementById("app-shell");
    root.textContent = "";

    const accountPillText = createNode("span", { class: "ui-icon-morph", id: "account-pill-text", text: "Checking email setup..." });
    const accountPill = createNode("span", { class: "account-pill", id: "account-pill", "data-connected": "false" }, [accountPillText]);

    const btnCheckReplies = makeButton("btn-check-replies", "Check Replies", "Check sent mail and your car-shopping inbox so you don't reply twice", "ui-btn-subtle", "frequent");
    const btnToggleContact = makeButton("btn-toggle-contact", "Contact Info", "Edit your name, email, and phone used for forms", "ui-btn-subtle", "frequent");
    const btnToggleSetup = makeButton("btn-toggle-setup", "Email Setup", "Open or hide email account setup", "ui-btn-subtle", "frequent");
    const btnTheme = makeButton("btn-theme", "Theme", "Switch light or dark theme", "", "frequent");
    const btnCloseTop = makeButton("btn-close-top", "Done & Close", "Save notes and review results, then close", "", "frequent");

    const inboxStatus = createNode("div", { class: "inbox-status", id: "inbox-status", role: "status", hidden: true });
    const topbar = createNode("header", { class: "topbar" }, [
      createNode("div", { class: "topbar-title-group" }, [
        createNode("h1", { text: "Quote Email Review" }),
        accountPill,
      ]),
      createNode("div", { class: "topbar-actions" }, [inboxStatus, btnCheckReplies, btnCloseTop]),
    ]);

    const btnHideContact = makeButton("btn-hide-contact", "Hide Contact Info", "Collapse your contact details panel", "", "frequent");
    const inputFirstName = createNode("input", { id: "input-first-name", type: "text", placeholder: "First name" });
    const inputLastName = createNode("input", { id: "input-last-name", type: "text", placeholder: "Last name" });
    const inputContactEmail = createNode("input", { id: "input-contact-email", type: "email", placeholder: "Reply email for dealer forms" });
    const inputContactPhone = createNode("input", { id: "input-contact-phone", type: "tel", placeholder: "Needed only if dealer requires *Phone" });
    const inputOmitPhoneText = createNode("input", { id: "input-omit-phone-text", type: "checkbox" });
    const inputPhoneOnlyRequired = createNode("input", { id: "input-phone-only-required", type: "checkbox" });
    const btnSaveContact = makeButton("btn-save-contact", "Save Contact Info", "Save your name, email, phone, and privacy options", "ui-btn-primary", "frequent", "submit");
    const contactStatus = createNode("div", { class: "status-banner", id: "contact-status", role: "status", hidden: true });

    const contactForm = createNode("form", { class: "contact-form", id: "contact-form" }, [
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-first-name", text: "First Name" }), inputFirstName]),
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-last-name", text: "Last Name" }), inputLastName]),
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-contact-email", text: "Your Reply Email (For Forms)" }), inputContactEmail]),
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-contact-phone", text: "Phone Number (If Form Requires *Phone)" }), inputContactPhone]),
      createNode("div", {}, [btnSaveContact]),
    ]);

    const contactPrefsRow = createNode("div", { class: "contact-prefs-row" }, [
      createNode("label", { class: "check-option", for: "input-omit-phone-text" }, [
        inputOmitPhoneText,
        createNode("span", { text: "Do not include phone number in message text" }),
      ]),
      createNode("label", { class: "check-option", for: "input-phone-only-required" }, [
        inputPhoneOnlyRequired,
        createNode("span", { text: "Only fill Phone form box if dealer requires it (*Phone)" }),
      ]),
    ]);

    const contactWrap = createNode("section", { class: "ui-expand-morph", id: "contact-drawer-wrap", "data-open": "false" }, [
      createNode("div", { class: "ui-expand-morph-inner" }, [
        createNode("div", { class: "setup-drawer" }, [
          createNode("div", { class: "setup-header" }, [
            createNode("p", {
              class: "setup-intro",
              text: "Saved locally only to pre-fill dealer web contact forms and update message signoffs. No email sign-in or app passcode required.",
            }),
            btnHideContact,
          ]),
          contactForm,
          contactPrefsRow,
          createNode("p", { class: "hint-text", text: "If a form requires your phone, the message asks for email only. Let calls go to voicemail. Reply STOP to a known dealer's automated opt-out text; block and report unknown senders without replying." }),
          contactStatus,
        ]),
      ]),
    ]);

    const btnHideSetup = makeButton("btn-hide-setup", "Hide Setup", "Collapse the email setup panel", "", "frequent");
    const btnOpenGmailSignup = makeButton("btn-open-gmail-signup", "Create New Gmail", "Open Google account creation in browser", "ui-btn-primary", "rare");
    const btnOpenOutlookSignup = makeButton("btn-open-outlook-signup", "Create New Outlook", "Open Outlook account creation in browser", "ui-btn-subtle", "rare");
    const btnOpenTwoStep = makeButton(
      "btn-open-two-step",
      "1. Turn on 2-Step Verification",
      "Required first on Google before App Passcodes becomes available for your account",
      "ui-btn-subtle",
      "rare"
    );
    const btnOpenAppPw = makeButton(
      "btn-open-app-pw",
      "2. Get App Passcode",
      "Click Turn on 2-Step Verification next to this first if Google says the setting is unavailable",
      "ui-btn-subtle",
      "rare"
    );

    const inputEmail = createNode("input", {
      id: "input-email",
      type: "email",
      placeholder: "Enter dedicated email address",
      required: "required",
    });
    const inputPassword = createNode("input", {
      id: "input-password",
      type: "password",
      placeholder: "16-character security code",
      required: "required",
    });
    const btnConnectSubmit = makeButton("btn-connect-submit", "Verify & Connect", "Verify login and connect dedicated email", "ui-btn-primary", "rare", "submit");
    const setupStatus = createNode("div", { class: "status-banner", id: "setup-status", role: "status", hidden: true });

    const connectForm = createNode("form", { class: "setup-form", id: "connect-form" }, [
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "input-email", text: "Dedicated Car-Shopping Email" }),
        inputEmail,
      ]),
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "input-password", text: "Email App Passcode" }),
        inputPassword,
      ]),
      createNode("div", {}, [btnConnectSubmit]),
    ]);

    const setupGuideHint = createNode("p", {
      class: "hint-text",
      text: "Note: Google hides App Passcodes until 2-Step Verification is turned on for that account (and some managed accounts block it). Turn on Step 1 first, or skip setup and open Open in Gmail Web under More options below to send directly from your browser.",
    });

    const setupWrap = createNode("section", { class: "ui-expand-morph", id: "setup-drawer-wrap", "data-open": "false" }, [
      createNode("div", { class: "ui-expand-morph-inner" }, [
        createNode("div", { class: "setup-drawer" }, [
          createNode("div", { class: "setup-header" }, [
            createNode("p", {
              class: "setup-intro",
              text: "Recommended: create or connect a dedicated email just for car quotes so dealers cannot clutter your main inbox.",
            }),
            btnHideSetup,
          ]),
          createNode("div", { class: "setup-quick-row" }, [btnOpenGmailSignup, btnOpenOutlookSignup, btnOpenTwoStep, btnOpenAppPw]),
          connectForm,
          setupGuideHint,
          setupStatus,
        ]),
      ]),
    ]);

    const sidebarSummary = createNode("span", { class: "sidebar-summary", id: "sidebar-summary", text: "Loading drafts..." });
    const btnApproveAll = makeButton("btn-approve-all", "Approve Initial Requests", "Approve initial requests only. Review each follow-up separately.", "ui-btn-subtle", "frequent");
    const btnOpenManualBatch = makeButton(
      "btn-open-manual-batch",
      "Open Next 5 Forms",
      "Open the next 5 unsubmitted contact forms as tabs in one Chrome window to save RAM. Forms auto-fill in the background; click Submit on each, then click again for the next 5.",
      "ui-btn-primary",
      "frequent"
    );
    btnOpenManualBatch.hidden = true;
    const draftList = createNode("div", { class: "draft-list ui-rubber-scroll", id: "draft-list", role: "listbox", "aria-label": "Email drafts" });

    const sidebar = createNode("aside", { class: "sidebar", id: "draft-queue", tabindex: "-1" }, [
      createNode("div", { class: "sidebar-head" }, [sidebarSummary, btnApproveAll, btnOpenManualBatch]),
      draftList,
    ]);

    const globalStatus = createNode("div", { id: "global-status", class: "status-banner", role: "status", hidden: true });
    const queueBarText = createNode("span", { class: "queue-bar-text", id: "queue-bar-text", text: "" });
    const btnStopActive = makeButton("btn-stop-active", "Skip Frozen / Stop Current", "Abort the current submission if stalled and continue to next queued dealer", "", "frequent");
    const queueBar = createNode("div", { id: "queue-bar", class: "queue-bar", "data-stalled": "false", hidden: true }, [
      queueBarText,
      createNode("div", { class: "queue-bar-actions" }, [btnStopActive]),
    ]);
    const draftHeading = createNode("h2", { id: "draft-heading", tabindex: "-1", text: "Select a draft" });
    const draftMeta = createNode("div", { class: "vehicle-meta", id: "draft-meta" });
    const linkListing = createNode("a", {
      class: "link-btn",
      id: "link-listing",
      href: "#listing",
      target: "_blank",
      rel: "noopener noreferrer",
      title: "Open this listing page to see dealer details or find their contact link",
      text: "Open Listing",
    });
    const linkDealerContact = createNode("a", {
      class: "link-btn",
      id: "link-dealer-contact",
      href: "#contact",
      target: "_blank",
      rel: "noopener noreferrer",
      title: "Open this dealer's web contact form link",
      hidden: true,
      text: "Dealer Contact Form",
    });

    const fieldToTooltip = "Click Open Listing or Dealer Contact Form above to find the link or dealer email.";
    const fieldTo = createNode("input", {
      id: "field-to",
      type: "text",
      title: fieldToTooltip,
      placeholder: "Click Open Listing or Dealer Contact Form above to find the link or email",
    });
    const missingEmailHint = createNode("p", {
      class: "hint-text",
      id: "missing-email-hint",
      hidden: true,
      text: "Click Open Listing or Dealer Contact Form above to find the link or salesperson email, then paste it above or use More options to copy the formatted text.",
    });
    const formBadge = createNode("span", { class: "status-tag", id: "form-badge", "data-state": "approved", text: "Form Detected" });
    const formUrlLink = createNode("a", {
      class: "link-btn",
      id: "form-url-link",
      href: "#form",
      title: "Open the detected dealer contact form page in your default browser",
      text: "Open Form Page",
    });
    const formNote = createNode("p", { class: "hint-text", id: "form-note", text: "Checking dealer contact form..." });
    const formBlockBanner = createNode("div", { class: "status-banner", id: "form-block-banner", role: "status", hidden: true });
    const formPreviewGrid = createNode("div", { class: "form-preview-grid", id: "form-preview-grid" });
    const formPreviewCard = createNode("div", { class: "form-preview-card", id: "form-preview-card", hidden: true }, [
      createNode("div", { class: "form-preview-head" }, [
        createNode("div", { class: "form-preview-title" }, [formBadge, formUrlLink]),
      ]),
      formNote,
      formBlockBanner,
      formPreviewGrid,
    ]);

    const negotiationBanner = createNode("div", { id: "negotiation-banner", class: "status-banner", role: "status", hidden: true });
    const replyBadge = createNode("span", { class: "status-tag", id: "reply-badge", "data-state": "approved", text: "Dealer Reply" });
    const replyFromMeta = createNode("span", { class: "vehicle-meta", id: "reply-from-meta", text: "" });
    const replySnippet = createNode("pre", { class: "reply-snippet", id: "reply-snippet", text: "" });
    const replyContext = createNode("p", { class: "hint-text", id: "reply-context", hidden: true });
    const replyCard = createNode("div", { class: "reply-card", id: "reply-card", hidden: true }, [
      createNode("div", { class: "form-preview-head" }, [
        createNode("div", { class: "form-preview-title" }, [replyBadge, replyFromMeta]),
      ]),
      replySnippet,
      replyContext,
    ]);

    const fieldSubject = createNode("input", { id: "field-subject", type: "text" });
    const fieldBody = createNode("textarea", { id: "field-body" });
    const fieldAiNote = createNode("textarea", {
      id: "field-ai-note",
      rows: 2,
      placeholder: "For example: drop the question they already answered", autofocus: true,
    });

    const addAttachment = makeButton("add-attachment", "Attach File", "Choose a PDF, image, or text file to include in this email", "ui-btn-subtle", "frequent");
    const attachmentInput = createNode("input", { id: "attachment-file", type: "file", accept: ".pdf,.png,.jpg,.jpeg,.txt", hidden: true });
    const outgoingFiles = createNode("ul", { id: "outgoing-files", class: "attachment-list" });
    const incomingFiles = createNode("ul", { id: "incoming-files", class: "attachment-list" });
    const receivedFiles = createNode("details", { id: "received-files", hidden: true }, [
      createNode("summary", { text: "Dealer documents (private)" }), incomingFiles,
    ]);
    const attachmentStatus = createNode("p", { id: "attachment-status", class: "status-banner", role: "status", hidden: true });
    const attachmentSection = createNode("section", { class: "attachment-section", "aria-labelledby": "outgoing-attachment-title", hidden: true }, [
      createNode("div", { class: "attachment-heading" }, [
        createNode("h3", { id: "outgoing-attachment-title", text: "Email attachments" }), addAttachment,
      ]),
      attachmentInput, outgoingFiles, attachmentStatus,
    ]);
    const reviewContext = createNode("details", { class: "review-context", hidden: true }, [
      createNode("summary", { text: "Dealer reply and pricing context" }),
      replyCard, receivedFiles, negotiationBanner,
    ]);

    const editorPane = createNode("section", { class: "editor-pane ui-rubber-scroll", id: "editor-pane", "aria-live": "polite" }, [
      createNode("div", { class: "vehicle-bar" }, [
        createNode("div", {}, [draftHeading, draftMeta]),
        createNode("div", { class: "link-row" }, [linkListing, linkDealerContact,
          createNode("a", { class: "link-btn browse-drafts", href: "#draft-queue", text: "Browse drafts" }),
        ]),
      ]),
      globalStatus,
      queueBar,
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-to", title: fieldToTooltip, text: "To (Dealer Internet Sales Email)" }),
        fieldTo,
        missingEmailHint,
      ]),
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-subject", text: "Subject" }),
        fieldSubject,
      ]),
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-body", id: "body-label", text: "Message to review" }),
        fieldBody,
      ]),
      attachmentSection, reviewContext, formPreviewCard,
    ]);

    const mainWorkspace = createNode("main", { class: "workspace", id: "main-workspace" }, [editorPane, sidebar]);

    const btnApprove = makeButton("btn-approve", "Approve for Later", "Save this draft to the approved list without sending it", "", "frequent");
    const btnApproveSend = makeButton("btn-approve-send", "Approve & Send", "Review and confirm sending this email only", "ui-btn-primary", "frequent");
    const btnFeedback = makeButton("btn-feedback", "Give AI Feedback", "Ask AI to revise this draft without sending it to the dealer", "", "frequent");
    btnFeedback.setAttribute("aria-controls", "ai-note-section");
    btnFeedback.setAttribute("aria-haspopup", "dialog");
    const btnSkip = makeButton("btn-skip", "Skip Dealer", "Skip this dealer and move to the next draft", "", "frequent");
    const btnSaveDraft = makeButton("btn-save-draft", "Save Edits", "Save current edits without approving", "", "frequent");
    const btnAiReviseClose = makeButton("btn-ai-revise-close", "Send AI Feedback", "Send all saved notes together and close review", "", "rare");
    btnAiReviseClose.hidden = true;
    const btnFeedbackReturn = makeButton("feedback-return", "Back to Draft", "Continue reviewing", "", "frequent");
    const btnFeedbackSave = makeButton("feedback-save", "Save Note & Keep Reviewing", "Save only this draft's note without closing review", "ui-btn-primary", "frequent");
    const feedbackTitle = createNode("h3", { id: "feedback-title", text: "Feedback on this draft" });
    const feedbackHelp = "Save a note on each draft you want changed. Done & Close sends all saved notes and the review results to your chat.";
    const feedbackStatus = createNode("p", { id: "feedback-status", class: "inbox-status", role: "status", text: feedbackHelp });
    const feedbackPanel = createNode("dialog", { class: "confirm-dialog ai-note-section ui-mask-reveal", id: "ai-note-section", "aria-labelledby": "feedback-title" }, [
      feedbackTitle,
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-ai-note", text: "What should AI change?" }),
        fieldAiNote,
      ]),
      feedbackStatus,
      createNode("div", { class: "modal-actions" }, [btnFeedbackReturn, btnFeedbackSave]),
    ]);
    const btnSendApproved = makeButton("btn-send-approved", "Send Approved", "Review recipients and send approved emails", "ui-btn-primary", "rare");
    const btnMoreToggle = makeButton("btn-more-toggle", "More options", "Show Gmail Web, copy text, and close controls", "ui-btn-subtle", "frequent");
    btnMoreToggle.setAttribute("aria-expanded", "false");

    const btnInspectAllForms = makeButton("btn-inspect-all-forms", "Re-check Forms", "Re-inspect all dealer contact forms for required fields and character limits", "", "frequent");
    const btnGmailWeb = makeButton("btn-gmail-web", "Open in Gmail Web", "Open prefilled draft in Gmail Web", "", "frequent");
    const btnCopyFormatted = makeButton("btn-copy-formatted", "Copy Subject & Message", "Copy formatted email text to clipboard", "", "frequent");
    const btnMarkSent = makeButton("btn-mark-sent", "Mark as Sent Manually", "Mark this draft as sent", "", "frequent");
    const btnDoneClose = makeButton("btn-done-close", "Done & Close Window", "Save changes and close window", "", "rare");

    const moreDrawerWrap = createNode("div", { class: "ui-expand-morph", id: "more-drawer-wrap", "data-open": "false" }, [
      createNode("div", { class: "ui-expand-morph-inner" }, [
        createNode("div", { class: "more-drawer-row" }, [btnToggleContact, btnToggleSetup, btnTheme, btnInspectAllForms, btnSkip, btnSaveDraft, btnGmailWeb, btnCopyFormatted, btnDoneClose]),
      ]),
    ]);

    const sendStatus = createNode("div", { id: "send-status", class: "status-banner", role: "status", hidden: true });
    const footerBar = createNode("footer", { class: "footer-bar" }, [
      sendStatus,
      createNode("div", { class: "footer-row" }, [
        createNode("div", { class: "footer-group" }, [btnApproveSend, btnApprove, btnMarkSent, btnFeedback]),
        createNode("div", { class: "footer-group" }, [btnAiReviseClose, btnSendApproved, btnMoreToggle]),
      ]),
      moreDrawerWrap,
    ]);

    const confirmTitle = createNode("h3", { id: "confirm-title", text: "Confirm Sending Approved Emails" });
    const confirmDesc = createNode("p", { class: "setup-intro", id: "confirm-desc", role: "status" });
    const confirmList = createNode("ul", { class: "modal-list send-list", id: "confirm-list" });
    const sendProgress = createNode("progress", { id: "send-progress", class: "send-progress", "aria-label": "Emails confirmed by draft", hidden: true });
    const btnConfirmCancel = makeButton("btn-confirm-cancel", "Cancel", "Cancel sending", "", "frequent");
    const btnConfirmSend = makeButton("btn-confirm-send", "Send Now", "Confirm and send approved emails", "ui-btn-primary", "rare");
    const confirmDialog = createNode("dialog", { class: "confirm-dialog ui-mask-reveal", id: "confirm-dialog", "aria-labelledby": "confirm-title" }, [
      confirmTitle,
      confirmDesc,
      sendProgress,
      confirmList,
      createNode("div", { class: "modal-actions" }, [btnConfirmCancel, btnConfirmSend]),
    ]);

    const mappingTitle = createNode("h3", { id: "mapping-title", text: "Verify Contact Form Field Mapping" });
    const mappingDesc = createNode("p", { class: "setup-intro", id: "mapping-desc" });
    const inputMappingPhone = createNode("input", {
      id: "input-mapping-phone",
      type: "tel",
      placeholder: "Enter phone number required by this dealer form",
    });
    const btnMappingSavePhone = makeButton("btn-mapping-save-phone", "Save Phone", "Save phone number and re-check fields", "ui-btn-primary", "frequent");
    const mappingPhoneBox = createNode("div", { class: "mapping-phone-fix", id: "mapping-phone-box", hidden: true }, [
      createNode("label", { for: "input-mapping-phone", text: "This dealer marks Phone as required (*Phone). Add a number to continue:" }),
      createNode("div", { class: "mapping-phone-row" }, [inputMappingPhone, btnMappingSavePhone]),
    ]);
    const mappingTable = createNode("div", { class: "mapping-table", id: "mapping-table" });
    const inputMappingConsent = createNode("input", { id: "input-mapping-consent", type: "checkbox" });
    const mappingConsentLabel = createNode("label", { for: "input-mapping-consent", id: "mapping-consent-label", text: "I agree to check the dealer's required consent box before submitting." });
    const mappingConsentBox = createNode("div", { class: "mapping-phone-fix", id: "mapping-consent-box", hidden: true }, [
      createNode("div", { class: "mapping-phone-row" }, [inputMappingConsent, mappingConsentLabel]),
    ]);
    const mappingBlockReason = createNode("div", { class: "status-banner", id: "mapping-block-reason", role: "status", hidden: true });
    const mappingFillGuide = createNode("p", {
      class: "hint-text",
      id: "mapping-fill-only-guide",
      hidden: true,
      text: "Using Fill Only (Review in Browser): Focus the opened Chrome window, wait ~10 seconds for the page to navigate and pre-fill the form (complete any security check if shown), then click Submit. CarFinder watches that tab and marks it Sent automatically when confirmed.",
    });
    const btnMappingSkip = makeButton("btn-mapping-skip", "Skip Dealer", "Skip this dealer and move to next", "", "frequent");
    const btnMappingCancel = makeButton("btn-mapping-cancel", "Back to Edits", "Cancel and edit draft or contact details", "", "frequent");
    const btnMappingMarkSent = makeButton(
      "btn-mapping-mark-sent",
      "Mark as Sent Manually",
      "Mark this draft as sent if you already submitted it manually in your browser",
      "",
      "frequent"
    );
    const btnMappingFillOnly = makeButton(
      "btn-mapping-fill-only",
      "Fill Only (Review in Browser)",
      "Open this dealer contact form in Chrome and fill all fields without submitting",
      "",
      "rare"
    );
    const btnMappingFillSubmit = makeButton(
      "btn-mapping-fill-submit",
      "Fill & Submit",
      "Run Chrome silently in the background, fill all fields, submit, and confirm receipt before marking Sent",
      "ui-btn-primary",
      "rare"
    );
    const mappingBody = createNode("div", { class: "mapping-body ui-rubber-scroll", id: "mapping-body" }, [
      mappingPhoneBox,
      mappingTable,
      mappingConsentBox,
      mappingBlockReason,
      mappingFillGuide,
    ]);
    const mappingDialog = createNode("dialog", { class: "confirm-dialog mapping-dialog ui-mask-reveal", id: "mapping-dialog", "aria-labelledby": "mapping-title" }, [
      mappingTitle,
      mappingDesc,
      mappingBody,
      createNode("div", { class: "modal-actions" }, [btnMappingSkip, btnMappingCancel, btnMappingMarkSent, btnMappingFillOnly, btnMappingFillSubmit]),
    ]);

    const closeTitle = createNode("h3", { id: "close-title", text: "Submissions Still Running" });
    const closeDesc = createNode("p", {
      class: "setup-intro",
      id: "close-desc",
      text: "Would you like to continue these submissions in the background, or cancel them all and close?",
    });
    const closeQueueList = createNode("ul", { class: "modal-list", id: "close-queue-list" });
    const btnCloseStay = makeButton("btn-close-stay", "Stay Open", "Return to the review window", "", "frequent");
    const btnCloseCancelAll = makeButton("btn-close-cancel-all", "Cancel All & Close", "Stop active and queued submissions immediately and close", "", "rare");
    const btnCloseContinue = makeButton(
      "btn-close-continue",
      "Continue in Background & Close",
      "Close this window while CarFinder finishes submitting all queued forms in the background",
      "ui-btn-primary",
      "rare"
    );
    const closeDialog = createNode("dialog", { class: "confirm-dialog ui-mask-reveal", id: "close-dialog", "aria-labelledby": "close-title" }, [
      closeTitle,
      closeDesc,
      closeQueueList,
      createNode("div", { class: "modal-actions" }, [btnCloseStay, btnCloseCancelAll, btnCloseContinue]),
    ]);

    const filePreviewTitle = createNode("h3", { id: "file-preview-title", text: "Attachment preview" });
    const filePreviewFrame = createNode("iframe", { class: "file-preview-frame", title: "Attachment preview" });
    const filePreviewText = createNode("pre", { class: "file-preview-frame file-preview-text", hidden: true });
    const filePreviewExternal = createNode("a", { class: "link-btn", target: "_blank", rel: "noopener", text: "Open in Browser" });
    const filePreviewDone = makeButton("file-preview-done", "Done", "Close the attachment preview", "ui-btn-primary", "frequent");
    const filePreviewDialog = createNode("dialog", { class: "confirm-dialog file-preview-dialog ui-mask-reveal", "aria-labelledby": "file-preview-title" }, [
      filePreviewTitle, filePreviewFrame, filePreviewText,
      createNode("div", { class: "modal-actions" }, [filePreviewExternal, filePreviewDone]),
    ]);

    root.appendChild(topbar);
    root.appendChild(contactWrap);
    root.appendChild(setupWrap);
    root.appendChild(mainWorkspace);
    root.appendChild(footerBar);
    root.appendChild(feedbackPanel);
    root.appendChild(confirmDialog);
    root.appendChild(mappingDialog);
    root.appendChild(closeDialog);
    root.appendChild(filePreviewDialog);

    const fileRemoveTitle = createNode("h3", { id: "file-remove-title" });
    const fileRemoveKeep = makeButton("file-remove-keep", "Keep File", "Leave the file attached", "ui-btn-primary", "frequent");
    const fileRemoveConfirm = makeButton("file-remove-confirm", "Remove File", "Remove this file from the draft", "", "rare");
    const confirmFileRemoveDialog = createNode("dialog", { class: "confirm-dialog ui-mask-reveal", "aria-labelledby": "file-remove-title" }, [
      fileRemoveTitle,
      createNode("div", { class: "modal-actions" }, [fileRemoveKeep, fileRemoveConfirm]),
    ]);
    root.appendChild(confirmFileRemoveDialog);

    return {
      appShell: root,
      mainWorkspace: mainWorkspace,
      accountPill: accountPill,
      accountPillText: accountPillText,
      btnCheckReplies: btnCheckReplies,
      btnInspectAllForms: btnInspectAllForms,
      btnToggleContact: btnToggleContact,
      btnHideContact: btnHideContact,
      contactWrap: contactWrap,
      contactForm: contactForm,
      inputFirstName: inputFirstName,
      inputLastName: inputLastName,
      inputContactEmail: inputContactEmail,
      inputContactPhone: inputContactPhone,
      inputOmitPhoneText: inputOmitPhoneText,
      inputPhoneOnlyRequired: inputPhoneOnlyRequired,
      btnSaveContact: btnSaveContact,
      contactStatus: contactStatus,
      btnToggleSetup: btnToggleSetup,
      btnHideSetup: btnHideSetup,
      setupWrap: setupWrap,
      formPreviewCard: formPreviewCard,
      formBadge: formBadge,
      formUrlLink: formUrlLink,
      formNote: formNote,
      formBlockBanner: formBlockBanner,
      formPreviewGrid: formPreviewGrid,
      negotiationBanner: negotiationBanner,
      editorPane, reviewContext, feedbackTitle, feedbackHelp, feedbackStatus, btnFeedbackReturn, btnFeedbackSave,
      replyCard: replyCard,
      replyBadge: replyBadge,
      replyFromMeta: replyFromMeta,
      replySnippet: replySnippet,
      replyContext: replyContext,
      btnOpenGmailSignup: btnOpenGmailSignup,
      btnOpenOutlookSignup: btnOpenOutlookSignup,
      btnOpenTwoStep: btnOpenTwoStep,
      btnOpenAppPw: btnOpenAppPw,
      connectForm: connectForm,
      inputEmail: inputEmail,
      inputPassword: inputPassword,
      btnConnectSubmit: btnConnectSubmit,
      setupStatus: setupStatus,
      globalStatus: globalStatus,
      sendStatus: sendStatus,
      queueBar: queueBar,
      queueBarText: queueBarText,
      btnStopActive: btnStopActive,
      sidebarSummary: sidebarSummary,
      draftList: draftList,
      draftHeading: draftHeading,
      draftMeta: draftMeta,
      linkListing: linkListing,
      linkDealerContact: linkDealerContact,
      fieldTo: fieldTo,
      missingEmailHint: missingEmailHint,
      fieldSubject: fieldSubject,
      fieldBody: fieldBody,
      addAttachment, attachmentInput, outgoingFiles, incomingFiles, receivedFiles, attachmentStatus, attachmentSection,
      filePreviewDialog, filePreviewTitle, filePreviewFrame, filePreviewText, filePreviewDone, filePreviewExternal,
      confirmFileRemoveDialog, fileRemoveTitle, fileRemoveKeep, fileRemoveConfirm,
      fieldAiNote: fieldAiNote,
      btnApproveAll: btnApproveAll,
      btnOpenManualBatch: btnOpenManualBatch,
      btnApprove: btnApprove,
      btnApproveSend: btnApproveSend,
      btnFeedback: btnFeedback,
      feedbackPanel: feedbackPanel,
      sendProgress: sendProgress,
      inboxStatus: inboxStatus,
      btnSkip: btnSkip,
      btnSaveDraft: btnSaveDraft,
      btnAiReviseClose: btnAiReviseClose,
      btnSendApproved: btnSendApproved,
      btnMoreToggle: btnMoreToggle,
      moreDrawerWrap: moreDrawerWrap,
      btnGmailWeb: btnGmailWeb,
      btnCopyFormatted: btnCopyFormatted,
      btnMarkSent: btnMarkSent,
      btnDoneClose: btnDoneClose,
      btnCloseTop: btnCloseTop,
      btnTheme: btnTheme,
      confirmDialog: confirmDialog,
      confirmTitle: confirmTitle,
      confirmDesc: confirmDesc,
      confirmList: confirmList,
      btnConfirmCancel: btnConfirmCancel,
      btnConfirmSend: btnConfirmSend,
      mappingDialog: mappingDialog,
      mappingTitle: mappingTitle,
      mappingDesc: mappingDesc,
      mappingPhoneBox: mappingPhoneBox,
      inputMappingPhone: inputMappingPhone,
      btnMappingSavePhone: btnMappingSavePhone,
      mappingTable: mappingTable,
      mappingConsentBox: mappingConsentBox,
      inputMappingConsent: inputMappingConsent,
      mappingConsentLabel: mappingConsentLabel,
      mappingBlockReason: mappingBlockReason,
      mappingFillGuide: mappingFillGuide,
      btnMappingSkip: btnMappingSkip,
      btnMappingCancel: btnMappingCancel,
      btnMappingMarkSent: btnMappingMarkSent,
      btnMappingFillOnly: btnMappingFillOnly,
      btnMappingFillSubmit: btnMappingFillSubmit,
      closeDialog: closeDialog,
      closeQueueList: closeQueueList,
      btnCloseStay: btnCloseStay,
      btnCloseCancelAll: btnCloseCancelAll,
      btnCloseContinue: btnCloseContinue,
    };
  }

  const elements = buildShell();

  function pulseConfirm(button) {
    if (!button) return;
    button.dataset.pulse = "idle";
    void button.offsetWidth;
    button.dataset.pulse = "confirmed";
  }

  function showStatus(bannerEl, message, tone) {
    bannerEl.textContent = message;
    bannerEl.dataset.tone = tone || "info";
    bannerEl.hidden = !message;
  }

  window.addEventListener("error", function (event) {
    showStatus(elements.globalStatus, event.message || "Unexpected window error occurred.", "error");
  });

  window.addEventListener("unhandledrejection", function (event) {
    const reason = event.reason && event.reason.message ? event.reason.message : "Action failed.";
    showStatus(elements.globalStatus, reason, "error");
  });

  async function apiRequest(url, options, timeoutMs) {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const waitMs = timeoutMs ?? (
      url.includes("/api/form/fill")
      || url.includes("/api/form/inspect-all")
      || url.includes("/api/form/open-manual-batch")
        ? 55000
        : 20000
    );
    const timer = controller && waitMs > 0
      ? setTimeout(function () {
          controller.abort();
        }, waitMs)
      : null;
    try {
      const fetchOpts = controller ? { ...(options || {}), signal: controller.signal } : options;
      const response = await fetch(url, fetchOpts);
      const data = await response.json();
      if (!response.ok || data.error) {
        throw new Error(data.error || "Request failed.");
      }
      return data;
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error("The request timed out before the window got a response.", { cause: err });
      }
      throw err instanceof Error ? err : new Error("Network communication error.", { cause: err });
    } finally {
      if (timer !== null) clearTimeout(timer);
    }
  }

  function hasPendingQueue() {
    const q = state.queue || {};
    return Boolean(q.active || (Array.isArray(q.queued) && q.queued.length > 0));
  }

  function isQueuedListing(listingId) {
    return Boolean(
      listingId &&
        Array.isArray(state.queue.queued) &&
        state.queue.queued.some(function (item) {
          return item.listing_id === listingId;
        })
    );
  }

  function isActiveListing(listingId) {
    return Boolean(listingId && state.queue.active && state.queue.active.listing_id === listingId);
  }

  function effectiveState(draft) {
    const sending = state.sendItems[draft.listing_id];
    if (draft.status === "sent" || sending === "sent") return "sent";
    if (sending === "sending") return "sending";
    if (draft.email_attempt_id) return "unconfirmed";
    if (sending === "queued") return "queued";
    if (isActiveListing(draft.listing_id)) return "submitting";
    if (isQueuedListing(draft.listing_id)) return "queued";
    if ((draft.ai_revision_note || "").trim()) return "revise";
    if (draft.approved) return "approved";
    if (draft.status === "skipped") return "skipped";
    return "draft";
  }

  function stateLabel(draftState) {
    const labels = {
      sent: "Sent",
      submitting: "Submitting",
      sending: "Sending",
      unconfirmed: "Check Sent",
      queued: "Queued",
      revise: "Feedback saved",
      approved: "Approved",
      skipped: "Skipped",
      draft: "Draft",
    };
    return labels[draftState] || "Draft";
  }

  function formatMoney(value) {
    const num = Number(value || 0);
    return num > 0 ? `$${Math.round(num).toLocaleString("en-US")}` : "N/A";
  }

  function hasEmailRecipients() {
    return state.drafts.some(function (draft) {
      return Boolean((draft.to_email || "").trim()) && draft.status !== "sent";
    });
  }

  function hasPendingFormDrafts() {
    return state.drafts.some(function (draft) {
      return !(draft.to_email || "").trim() && draft.status !== "sent" && draft.status !== "skipped";
    });
  }

  function pendingManualBatchDrafts() {
    const watching = new Set(Array.isArray(state.queue.watching) ? state.queue.watching : []);
    const results = state.queue.results || {};
    return reviewOrder()
      .map(function (entry) { return entry.draft; })
      .filter(function (draft) {
        const lid = draft.listing_id;
        const lastResult = results[lid] || {};
        return !(draft.to_email || "").trim()
          && draft.status !== "sent"
          && draft.status !== "skipped"
          && lastResult.status !== "closed"
          && Boolean(draft.dealer_contact_url || draft.listing_url)
          && !watching.has(lid)
          && !isActiveListing(lid)
          && !isQueuedListing(lid);
      });
  }

  function renderContactFields() {
    elements.inputFirstName.value = state.contact.first_name || "";
    elements.inputLastName.value = state.contact.last_name || "";
    elements.inputContactEmail.value = state.contact.email || "";
    elements.inputContactPhone.value = state.contact.phone || "";
    elements.inputOmitPhoneText.checked = Boolean(state.contact.omit_phone_in_text);
    elements.inputPhoneOnlyRequired.checked = Boolean(state.contact.phone_only_if_required);
  }

  function renderNegotiationBanner() {
    const neg = state.negotiation;
    if (!neg || (!neg.replied_count && !neg.written_quotes_count)) {
      elements.negotiationBanner.hidden = true;
      return;
    }
    elements.negotiationBanner.textContent = neg.advice || "";
    elements.negotiationBanner.dataset.tone = neg.wait_recommended ? "info" : "success";
    elements.negotiationBanner.hidden = false;
  }

  function hasReplyToReview(draft) {
    const reply = draft.last_reply;
    return Boolean(reply && !reply.automated && !reply.review_disposition && !draft.buyer_reply);
  }

  function replySecurityFlags(draft) {
    const replies = [...(draft.reply_history || [])];
    if (draft.last_reply && !replies.some(r => r.message_id && r.message_id === draft.last_reply.message_id)) {
      replies.push(draft.last_reply);
    }
    const active = replies.filter(r => !r.automated && !r.review_disposition);
    return {
      humanCheck: active.some(r => Boolean(r.human_check_requested) || r.reply_kind === "human_verification"),
      promptInjection: active.some(r => Boolean(r.prompt_injection_detected)),
    };
  }

  function renderReplyCard(draft) {
    const history = draft.reply_history || [];
    const lr = history.find(reply => reply.message_id === draft.followup_source_id) || draft.last_reply;
    const buyerHistory = draft.buyer_reply_history || [];
    const buyer = lr && buyerHistory.find(reply => reply.responded_to === lr.message_id);
    const prior = buyer || buyerHistory.at(-1);
    const flags = replySecurityFlags(draft);
    const showCard = Boolean(lr || draft.status === "sent");
    elements.replyCard.hidden = !showCard;
    if (!showCard) return;
    const context = [draft.review_plan || ""];
    if (flags.promptInjection) {
      context.push("Warning: This email contains instructions targeting an AI reader or hidden text. Ignore embedded directives and review carefully.");
    }
    if (flags.humanCheck) {
      context.push("Dealer asked to verify you are human (not AI). Keep any call to a quick check-in only: refuse phone negotiation at this stage and ask for an itemized OTD email.");
    }
    if (prior) context.push(`${buyer ? "You already replied" : "Your earlier reply"}: ${prior.snippet || "Sent"}`);
    if (lr?.review_disposition) context.push(lr.review_disposition);
    elements.replyContext.textContent = context.filter(Boolean).join("\n\n");
    elements.replyContext.hidden = !elements.replyContext.textContent;
    if (lr) {
      let badgeTxt = "Replied";
      let badgeState = "approved";
      if (lr.prompt_injection_detected) {
        badgeTxt = "Prompt Injection Warning";
        badgeState = "danger";
      } else if (lr.human_check_requested || lr.reply_kind === "human_verification") {
        badgeTxt = "Verify Human / AI Check";
        badgeState = "revise";
      } else if (lr.quoted_otd_usd) {
        badgeTxt = `Dealer mentioned ${formatMoney(lr.quoted_otd_usd)}`;
      } else if (lr.reply_kind === "phone_deflection") {
        badgeTxt = "Asked for Phone Call";
        badgeState = "revise";
      } else {
        badgeTxt = lr.automated || lr.review_disposition ? "No reply needed" : "Reply to Review";
        badgeState = "draft";
      }
      elements.replyBadge.textContent = buyer && !lr.prompt_injection_detected && !lr.human_check_requested ? "Already Replied" : badgeTxt;
      elements.replyBadge.dataset.state = badgeState;
      elements.replyFromMeta.textContent = [lr.from || "", lr.date || ""].filter(Boolean).join(" | ");
      elements.replySnippet.textContent = lr.body_text || lr.snippet || lr.subject || "";
      elements.replySnippet.hidden = !elements.replySnippet.textContent;
    } else {
      elements.replyBadge.textContent = "Awaiting Dealer Reply";
      elements.replyBadge.dataset.state = "draft";
      elements.replyFromMeta.textContent = draft.sent_at ? `Sent ${draft.sent_at.slice(0, 10)}` : "Sent via dealer site";
      elements.replySnippet.textContent = "Wait for the dealer's reply. CarFinder checks for replies when review opens.";
      elements.replySnippet.hidden = false;
    }
  }

  function hasPendingDrafts() {
    return state.drafts.some(draft => draft.status !== "sent" && draft.status !== "skipped");
  }

  function renderAccount() {
    const emailMode = hasEmailRecipients();
    const formMode = !emailMode && hasPendingDrafts();
    elements.btnCheckReplies.hidden = !state.account.connected;
    elements.btnToggleSetup.hidden = !emailMode && !state.account.connected;
    elements.btnInspectAllForms.hidden = !hasPendingFormDrafts();
    elements.btnApproveAll.hidden = !emailMode || !state.drafts.some(d => d.status !== "sent" && d.to_email && !d.followup_source_id && !d.reply_to_message_id);

    if (formMode) {
      elements.accountPill.dataset.connected = "true";
      elements.accountPillText.textContent = "Contact Form Mode";
      elements.accountPillText.dataset.changing = "false";
      if (!state.initializedDrawer) {
        elements.setupWrap.dataset.open = "false";
        elements.contactWrap.dataset.open = "true";
        state.initializedDrawer = true;
      }
      return;
    }

    elements.accountPill.dataset.connected = String(Boolean(state.account.connected));
    const labelText = state.account.connected
      ? `Signed in: ${state.account.email}`
      : "Not signed in";
    if (!state.initializedDrawer || elements.accountPillText.textContent === labelText) {
      elements.accountPillText.textContent = labelText;
      elements.accountPillText.dataset.changing = "false";
      if (!state.initializedDrawer) {
        elements.setupWrap.dataset.open = String(!state.account.connected);
        elements.contactWrap.dataset.open = "false";
        state.initializedDrawer = true;
      }
      return;
    }
    elements.accountPillText.dataset.changing = "true";
    setTimeout(function () {
      elements.accountPillText.textContent = labelText;
      elements.accountPillText.dataset.changing = "false";
    }, 60);
  }

  function reviewOrder() {
    const group = draft => {
      if (draft.status === "sent" || draft.status === "skipped") return 2;
      return draft.approved && !draft.ai_revision_note ? 1 : 0;
    };
    const time = draft => {
      const source = draft.reply_history?.find(reply => reply.message_id === draft.followup_source_id);
      return Date.parse(draft.review_ready_at || source?.date || "") || 0;
    };
    return state.drafts.map((draft, index) => ({ draft, index })).sort((a, b) => {
      const tier = group(a.draft) - group(b.draft);
      return tier || (group(a.draft) === 2 ? 0 : time(b.draft) - time(a.draft)) || a.index - b.index;
    });
  }

  function renderSidebar() {
    elements.draftList.textContent = "";
    let approvedCount = 0;
    let reviseCount = 0;
    let sentCount = 0;
    let pendingCount = 0;

    reviewOrder().forEach(function ({ draft, index }) {
      const itemState = effectiveState(draft);
      if (itemState === "draft") pendingCount += 1;
      if (itemState === "approved" && (draft.to_email || "").trim()) approvedCount += 1;
      if (itemState === "revise") reviseCount += 1;
      if (itemState === "sent") sentCount += 1;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "draft-item";
      btn.dataset.frequency = "frequent";
      btn.dataset.selected = String(index === state.selectedIndex);
      btn.dataset.listingId = draft.listing_id;
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", String(index === state.selectedIndex));

      const top = document.createElement("div");
      top.className = "draft-item-top";

      const title = document.createElement("span");
      title.className = "draft-item-title";
      const dealerTitle = draft.dealer_name || draft.listing_id || "Dealer";
      title.textContent = `#${draft.rank || index + 1} ${dealerTitle}`;

      const badge = document.createElement("span");
      badge.className = "status-tag";
      badge.dataset.state = itemState;
      badge.textContent = stateLabel(itemState);

      top.appendChild(title);
      top.appendChild(badge);
      const secFlags = replySecurityFlags(draft);
      if (secFlags.promptInjection) {
        top.appendChild(createNode("span", { class: "status-tag", "data-state": "danger", text: "Prompt Injection" }));
      }
      if (secFlags.humanCheck) {
        top.appendChild(createNode("span", { class: "status-tag", "data-state": "warn-strong", text: "Verify Human" }));
      }
      if (draft.status === "sent" && hasReplyToReview(draft)) {
        top.appendChild(createNode("span", { class: "status-tag", "data-state": "revise", text: "Review reply" }));
      }

      const sub = document.createElement("span");
      sub.className = "draft-item-sub";
      const carName = draft.vehicle_label || draft.subject || draft.listing_id || "";
      sub.textContent = carName;

      btn.appendChild(top);
      btn.appendChild(sub);
      const fileCount = draft.attachments?.length || 0;
      if (fileCount) {
        const word = fileCount === 1 ? "attachment" : "attachments";
        btn.appendChild(createNode("span", { class: "draft-attachment-count", text: `${fileCount} ${word}` }));
      }
      btn.addEventListener("click", async function () {
        try {
          await saveCurrentIfDirty();
          state.selectedIndex = index;
          renderSidebar();
          renderEditor();
          if (window.matchMedia("(max-width: 52rem)").matches) elements.editorPane.scrollIntoView();
          elements.draftHeading.focus({ preventScroll: true });
        } catch (error) {
          showStatus(elements.sendStatus, error.message, "error");
        }
      });

      elements.draftList.appendChild(btn);
    });

    const queueCount = (state.queue.queued ? state.queue.queued.length : 0) + (state.queue.active ? 1 : 0);
    const queueSuffix = queueCount > 0 ? `, ${queueCount} submitting` : "";
    elements.sidebarSummary.textContent = `${pendingCount} to review, ${approvedCount} approved, ${sentCount} sent, ${reviseCount} with feedback${queueSuffix}`;
    const manualBatchLeft = pendingManualBatchDrafts().length;
    elements.btnOpenManualBatch.hidden = manualBatchLeft === 0;
    if (manualBatchLeft > 0) {
      const nextCount = Math.min(5, manualBatchLeft);
      elements.btnOpenManualBatch.textContent = `Open Next ${nextCount} Form${nextCount === 1 ? "" : "s"} (${manualBatchLeft} left)`;
    }
    elements.btnSendApproved.textContent = `Send Approved (${approvedCount})`;
    elements.btnSendApproved.hidden = approvedCount === 0;
    elements.btnSendApproved.disabled = sendUnavailable();
    setFeedbackButton();
  }

  function setFeedbackButton() {
    const count = state.drafts.filter(draft => !["sent", "skipped"].includes(draft.status) && draft.ai_revision_note?.trim()).length;
    const button = elements.btnAiReviseClose;
    button.hidden = count === 0;
    button.disabled = state.closingConfirmed;
    button.textContent = state.liveFeedback ? `Send AI Feedback (${count}) & Close` : `Save Feedback (${count}) & Close`;
    button.title = state.liveFeedback ? "Send all saved notes to this chat and close review" : "Keep all notes saved and close review";
  }

  function updateFeedbackSave() {
    const saved = state.drafts[state.selectedIndex]?.ai_revision_note?.trim() || "";
    elements.btnFeedbackSave.disabled = elements.fieldAiNote.disabled || elements.fieldAiNote.value.trim() === saved;
  }

  function applyFeedbackState(data) {
    const wasListening = state.liveFeedback;
    state.liveFeedback = Boolean(data.live_feedback);
    setFeedbackButton();
    if (data.feedback_status) {
      showStatus(elements.globalStatus, data.feedback_status, "info");
    } else if (!wasListening && state.liveFeedback) {
      showStatus(elements.globalStatus, "Your chat is listening for revision notes.", "success");
    }
  }

  function renderEditor() {
    const draft = state.drafts[state.selectedIndex];
    elements.btnApprove.hidden = !draft || draft.status === "sent";
    elements.btnApproveSend.hidden = !draft || draft.status === "sent" || !String(draft.to_email || "").trim();
    elements.btnFeedback.hidden = !draft || ["sent", "skipped"].includes(draft.status);
    elements.btnFeedback.textContent = draft?.ai_revision_note?.trim() ? "Edit AI Feedback" : "Give AI Feedback";
    const sameDraft = draft && elements.fieldBody.dataset.listingId === draft.listing_id;
    if (!sameDraft || draft.status === "sent") {
      if (elements.feedbackPanel.open) elements.feedbackPanel.close();
      elements.reviewContext.open = draft?.status === "sent";
      elements.receivedFiles.open = false;
      elements.editorPane.scrollTop = 0;
    }
    if (!draft) {
      elements.draftHeading.textContent = "No email drafts found";
      elements.draftMeta.textContent = "";
      return;
    }
    const isSent = draft.status === "sent";
    document.getElementById("body-label").textContent = isSent ? "Sent message" : "Message to review";
    const isBusySubmit = isActiveListing(draft.listing_id) || isQueuedListing(draft.listing_id);
    const headingVehicle = draft.vehicle_label || draft.listing_id || "Vehicle Draft";
    elements.draftHeading.textContent = `#${draft.rank || state.selectedIndex + 1} ${headingVehicle}`;
    const dist = draft.distance_miles ? `${Math.round(draft.distance_miles)} mi` : "";
    elements.draftMeta.textContent = [draft.dealer_name, dist].filter(Boolean).join(" | ");

    elements.linkListing.href = draft.listing_url || "#listing";
    elements.linkListing.hidden = !draft.listing_url;
    if (draft.dealer_contact_url) {
      elements.linkDealerContact.href = draft.dealer_contact_url;
      elements.linkDealerContact.hidden = false;
    } else {
      elements.linkDealerContact.hidden = true;
    }

    elements.fieldTo.value = draft.to_email || "";
    elements.fieldSubject.value = draft.subject || "";
    elements.fieldBody.value = draft.body || "";
    elements.fieldBody.dataset.listingId = draft.listing_id || "";
    elements.fieldAiNote.value = draft.ai_revision_note || "";
    renderNegotiationBanner();
    renderReplyCard(draft);
    elements.reviewContext.hidden = elements.replyCard.hidden && elements.negotiationBanner.hidden;
    const hasToEmail = Boolean((draft.to_email || "").trim());
    elements.missingEmailHint.hidden = hasToEmail;
    elements.formPreviewCard.hidden = hasToEmail || isSent;
    if (!hasToEmail && !isSent) {
      loadAndRenderFormPreview(state.selectedIndex);
    }

    elements.fieldTo.disabled = isSent;
    elements.fieldSubject.disabled = isSent;
    elements.fieldBody.disabled = isSent;
    elements.btnApprove.disabled = isSent || isBusySubmit;
    elements.btnApprove.classList.toggle("ui-btn-primary", !hasToEmail);
    if (!hasToEmail) {
      elements.btnApprove.textContent = isSent
        ? "Sent"
        : isActiveListing(draft.listing_id)
          ? "Submitting in Background..."
          : isQueuedListing(draft.listing_id)
            ? "Queued in Background..."
            : "Verify & Fill Form";
    } else {
      elements.btnApprove.textContent = draft.approved ? "Approved. Next Draft" : "Approve for Later";
      elements.btnApproveSend.textContent = draft.approved ? "Send This Email" : "Approve & Send";
    }
    if (draft.listing_id && state.submitNotes[draft.listing_id] && !isSent) {
      elements.formNote.textContent = state.submitNotes[draft.listing_id];
    }
    updateSendControls();
    renderAttachments(draft);
    elements.btnSkip.disabled = isSent || isActiveListing(draft.listing_id);
    elements.btnSaveDraft.disabled = isSent;
    if (draft.email_attempt_id) {
      showStatus(elements.sendStatus, "Delivery is unconfirmed. Use Check Replies to look in Sent before sending anything else in this thread.", "info");
    }
    state.dirty = false;
  }

  function formCacheKey(draft) {
    const contactSig = [
      state.contact.first_name,
      state.contact.last_name,
      state.contact.email,
      state.contact.phone,
      Boolean(state.contact.omit_phone_in_text),
      Boolean(state.contact.phone_only_if_required),
      draft.form_block_reason || "",
      (draft.body || "").length,
    ].join("|");
    return `${draft.listing_id}:${contactSig}`;
  }

  function formatRowLimitMeta(item) {
    const parts = [];
    if (item.required) parts.push("Required");
    if (item.max_length && Number(item.max_length) > 0) {
      parts.push(`${item.char_count || 0} / ${item.max_length} chars`);
    } else if (item.char_count) {
      parts.push(`${item.char_count} chars`);
    }
    if (item.adjusted_for_limit) parts.push("Shortened to fit");
    if (item.value_note) parts.push(item.value_note);
    return parts.join(" | ");
  }

  function renderFormPreviewData(preview) {
    const hasMissing = Array.isArray(preview.missing_required_fields) && preview.missing_required_fields.length > 0;
    const hasAdjusted = Array.isArray(preview.adjusted_fields) && preview.adjusted_fields.length > 0;
    let badgeText = preview.badge || "Form Detected";
    if (hasMissing) {
      badgeText += ` | Needs ${preview.missing_required_fields.join(", ")}`;
    } else if (hasAdjusted) {
      badgeText += " | Fit to limit";
    }
    elements.formBadge.textContent = badgeText;
    elements.formBadge.dataset.state = (hasMissing || preview.has_captcha || preview.access_denied) ? "revise" : "approved";
    if (preview.form_url) {
      elements.formUrlLink.href = preview.form_url;
      elements.formUrlLink.hidden = false;
    } else {
      elements.formUrlLink.hidden = true;
    }
    elements.formNote.textContent = preview.note || "";
    if (preview.auto_submit_block_reason) {
      showStatus(elements.formBlockBanner, preview.auto_submit_block_reason, (preview.access_denied || preview.has_captcha) ? "warn" : "info");
    } else {
      showStatus(elements.formBlockBanner, "", "info");
    }
    elements.formPreviewGrid.textContent = "";
    (preview.fields || []).forEach(function (item) {
      const boxLabel = item.box_name || item.label || item.name;
      const limitMeta = formatRowLimitMeta(item);
      const keyText = limitMeta ? `${boxLabel} (${limitMeta})` : boxLabel;
      const keyNode = createNode("span", {
        class: "form-field-key",
        "data-missing": String(Boolean(item.missing_required)),
        text: keyText,
      });
      let displayVal = String(item.value || "");
      if (item.role === "message" && displayVal.length > 140) {
        displayVal = `${displayVal.slice(0, 140).replace(/\s+/g, " ")}... (open Verify & Fill Form to inspect full text)`;
      }
      const valNode = createNode("span", {
        class: "form-field-val",
        "data-missing": String(Boolean(item.missing_required)),
        text: displayVal,
      });
      elements.formPreviewGrid.appendChild(keyNode);
      elements.formPreviewGrid.appendChild(valNode);
    });
  }

  async function inspectDraftForm(index) {
    const draft = state.drafts[index];
    if (!draft) return null;
    const key = formCacheKey(draft);
    if (state.formPreviews[key]) {
      return state.formPreviews[key];
    }
    const data = await apiRequest("/api/form/inspect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ index: index }),
    });
    state.formPreviews[key] = data.form_preview;
    return data.form_preview;
  }

  async function loadAndRenderFormPreview(index) {
    const draft = state.drafts[index];
    if (!draft) return;
    const cacheKey = formCacheKey(draft);
    if (state.formPreviews[cacheKey]) {
      renderFormPreviewData(state.formPreviews[cacheKey]);
      return;
    }
    elements.formBadge.textContent = "Checking Form...";
    elements.formNote.textContent = "Inspecting dealer contact page for form boxes...";
    elements.formPreviewGrid.textContent = "";
    try {
      const preview = await inspectDraftForm(index);
      if (state.selectedIndex !== index || !preview) return;
      renderFormPreviewData(preview);
    } catch (err) {
      elements.formBadge.textContent = "Form Ready";
      elements.formNote.textContent = err.message || "Click Open Form Page to inspect in your browser.";
    }
  }

  function applyInspectData(formPreviews, inspectStatus) {
    if (formPreviews && typeof formPreviews === "object") {
      state.drafts.forEach(function (draft) {
        const lid = draft.listing_id;
        if (lid && formPreviews[lid]) {
          state.formPreviews[formCacheKey(draft)] = formPreviews[lid];
        }
      });
    }
    if (inspectStatus && typeof inspectStatus === "object") {
      state.inspectStatus = {
        running: Boolean(inspectStatus.running),
        total: Number(inspectStatus.total || 0),
        done: Number(inspectStatus.done || 0),
        active: inspectStatus.active || null,
      };
    }
    const current = state.drafts[state.selectedIndex];
    if (current && !(current.to_email || "").trim() && current.status !== "sent") {
      const key = formCacheKey(current);
      if (state.formPreviews[key]) {
        renderFormPreviewData(state.formPreviews[key]);
      } else if (state.inspectStatus.running) {
        elements.formNote.textContent = `Pre-checking dealer forms in background (${state.inspectStatus.done}/${state.inspectStatus.total})...`;
      }
    }
  }

  async function startBackgroundFormInspection(force) {
    if (!hasPendingFormDrafts()) return;
    const current = state.drafts[state.selectedIndex];
    const priorityIds = current && !(current.to_email || "").trim() && current.listing_id ? [current.listing_id] : [];
    try {
      const data = await apiRequest("/api/form/inspect-start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ priority_ids: priorityIds, force: Boolean(force) }),
      });
      applyInspectData(data.form_previews, data.inspect_status);
      if (state.inspectStatus.running) ensureQueuePolling();
    } catch (_err) {
      return;
    }
  }

  async function inspectAllFormsInBackground(manualTrigger) {
    if (!hasPendingFormDrafts()) return;
    if (manualTrigger) {
      elements.btnInspectAllForms.disabled = true;
      elements.btnInspectAllForms.textContent = "Inspecting...";
      showStatus(elements.globalStatus, "Checking all dealer contact forms in the background for required fields and character limits...", "info");
    }
    try {
      const data = await apiRequest("/api/form/inspect-all", { method: "POST", body: "{}" });
      applyInspectData(data.results || {}, { running: false, total: data.summary?.checked || 0, done: data.summary?.checked || 0, active: null });
      if (manualTrigger && data.summary) {
        const s = data.summary;
        const msg = `Checked ${s.checked} dealer forms: ${s.ready} ready, ${s.needs_phone} require Phone, ${s.shortened} compacted to fit dealer comment limits.`;
        showStatus(elements.globalStatus, msg, s.needs_phone > 0 ? "info" : "success");
        pulseConfirm(elements.btnInspectAllForms);
      }
    } catch (err) {
      if (manualTrigger) {
        showStatus(elements.globalStatus, err.message || "Form inspection failed.", "error");
      }
    } finally {
      elements.btnInspectAllForms.disabled = false;
      elements.btnInspectAllForms.textContent = "Re-check Forms";
    }
  }

  async function saveDraftToServer(overrides, explicitIndex) {
    const targetIndex = typeof explicitIndex === "number" ? explicitIndex : state.selectedIndex;
    const draft = state.drafts[targetIndex];
    if (!draft) return;
    const matchesDom = elements.fieldBody.dataset.listingId === String(draft.listing_id || "");
    const payload = {
      index: targetIndex,
      listing_id: draft.listing_id || "",
      to_email: matchesDom ? elements.fieldTo.value.trim() : (draft.to_email || ""),
      subject: matchesDom ? elements.fieldSubject.value : (draft.subject || ""),
      body: matchesDom ? elements.fieldBody.value : (draft.body || ""),
      ai_revision_note: matchesDom ? elements.fieldAiNote.value.trim() : (draft.ai_revision_note || ""),
      approved: matchesDom && state.dirty ? false : draft.approved,
      status: draft.status,
      ...overrides,
    };
    const data = await apiRequest("/api/draft/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.drafts[targetIndex] = data.draft;
    if (targetIndex === state.selectedIndex) {
      state.dirty = false;
      renderEditor();
    }
    renderSidebar();
    return data.draft;
  }

  async function saveCurrentIfDirty() {
    if (!state.dirty) return;
    await saveDraftToServer({});
  }

  function advanceToNextPending() {
    const next = reviewOrder().find(({ draft, index }) => index !== state.selectedIndex && effectiveState(draft) === "draft");
    if (!next) return;
    state.selectedIndex = next.index;
    renderSidebar();
    renderEditor();
  }

  async function openExternalUrl(url, message) {
    await apiRequest("/api/open-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url }),
    });
    if (message) {
      showStatus(elements.setupStatus, message, "info");
    }
  }

  function renderQueueBar() {
    const active = state.queue.active;
    const queued = Array.isArray(state.queue.queued) ? state.queue.queued : [];
    const watching = Array.isArray(state.queue.watching) ? state.queue.watching : [];
    if (!active && queued.length === 0 && watching.length === 0) {
      elements.queueBar.hidden = true;
      return;
    }
    elements.queueBar.hidden = false;
    const stalled = Boolean(active && active.stalled);
    elements.queueBar.dataset.stalled = String(stalled);
    const parts = [];
    if (active) {
      const rankTag = active.rank ? `#${active.rank} ` : "";
      const sec = Math.round(Number(active.elapsed_seconds || 0));
      if (stalled) {
        parts.push(`${rankTag}${active.dealer_name} is taking longer than usual (${sec}s) and may be stuck`);
      } else {
        parts.push(`Submitting ${rankTag}${active.dealer_name} in background (${sec}s)`);
      }
    }
    if (queued.length > 0) {
      parts.push(`${queued.length} queued next`);
    }
    if (watching.length > 0) {
      const watchNames = watching.map(function (lid) {
        const match = state.drafts.find(function (d) { return d.listing_id === lid; });
        return (match && match.dealer_name) || lid;
      });
      parts.push(`Watching browser submission for ${watchNames.join(", ")} (auto-marks Sent when confirmed)`);
    }
    elements.queueBarText.textContent = parts.join(" | ");
    elements.btnStopActive.hidden = !active;
  }

  function applyServerQueue(queuePayload, draftsPayload, extraPayload) {
    const incoming = queuePayload || { running: false, active: null, queued: [], watching: [], results: {} };
    state.queue = {
      running: Boolean(incoming.running),
      active: incoming.active || null,
      queued: Array.isArray(incoming.queued) ? incoming.queued : [],
      watching: Array.isArray(incoming.watching) ? incoming.watching : [],
      results: incoming.results || {},
    };
    if (Array.isArray(draftsPayload)) {
      if (state.dirty && state.drafts[state.selectedIndex]) {
        const curLid = state.drafts[state.selectedIndex].listing_id;
        draftsPayload.forEach(function (srvDraft, idx) {
          if (srvDraft.listing_id === curLid && state.dirty) {
            state.drafts[idx].status = srvDraft.status;
            state.drafts[idx].approved = srvDraft.approved;
          } else {
            state.drafts[idx] = srvDraft;
          }
        });
      } else {
        state.drafts = draftsPayload;
      }
    }
    if (extraPayload) {
      applyInspectData(extraPayload.form_previews, extraPayload.inspect_status);
    }
    Object.entries(state.queue.results).forEach(function (pair) {
      const lid = pair[0];
      const res = pair[1] || {};
      const fin = Number(res.finished_at || 0);
      if (fin > Number(state.seenResultTimes[lid] || 0)) {
        state.seenResultTimes[lid] = fin;
        const label = (dealerObj && dealerObj.dealer_name) || lid;
        const tone = res.submitted ? "success" : (res.has_captcha || res.access_denied || res.closed) ? "info" : "error";
        const msgText = res.closed
          ? "Tab closed before auto-confirmation. If you submitted it, click Mark as Sent Manually so it won't reopen; otherwise use Verify & Fill Form."
          : res.message;
        state.submitNotes[lid] = msgText || "";
        showStatus(elements.globalStatus, `${label}: ${msgText}`, tone);
      }
    });
    renderQueueBar();
    renderSidebar();
    if (!state.dirty) renderEditor();
    else updateSendControls();
    if (elements.closeDialog.open) {
      renderCloseDialogContent();
    }
    if (state.queue.running || state.queue.watching.length > 0 || state.inspectStatus.running) {
      ensureQueuePolling();
    } else if (state.pollTimer !== null) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function ensureQueuePolling() {
    if (state.pollTimer !== null) return;
    state.pollTimer = setInterval(async function () {
      try {
        const data = await apiRequest("/api/state", { method: "GET" }, 5000);
        applyServerQueue(data.queue, data.drafts, data);
      } catch (_err) {
        return;
      }
    }, 700);
  }

  function renderCloseDialogContent() {
    elements.closeQueueList.textContent = "";
    const active = state.queue.active;
    const queued = Array.isArray(state.queue.queued) ? state.queue.queued : [];
    if (active) {
      const rankTag = active.rank ? `#${active.rank} ` : "";
      const sec = Math.round(Number(active.elapsed_seconds || 0));
      elements.closeQueueList.appendChild(
        createNode("li", { text: `Submitting now: ${rankTag}${active.dealer_name} (${sec}s elapsed)` })
      );
    }
    queued.forEach(function (job) {
      const rankTag = job.rank ? `#${job.rank} ` : "";
      elements.closeQueueList.appendChild(createNode("li", { text: `Queued next: ${rankTag}${job.dealer_name}` }));
    });
  }

  function openCloseDialog(action, button) {
    state.pendingCloseAction = action;
    state.pendingCloseButton = button;
    renderCloseDialogContent();
    elements.mainWorkspace.setAttribute("inert", "");
    elements.closeDialog.showModal();
  }

  function closeCloseDialog() {
    if (elements.closeDialog.open) {
      elements.closeDialog.close();
    }
    elements.mainWorkspace.removeAttribute("inert");
  }

  function closeFinishedReview(message) {
    state.closingConfirmed = true;
    showStatus(elements.globalStatus, message || "Review saved. You can close this tab.", "success");
    updateSendControls();
    window.close();
  }

  async function finishAndClose(action, button, bgChoice) {
    if (!bgChoice && hasPendingQueue()) {
      openCloseDialog(action, button);
      return;
    }
    closeCloseDialog();
    if (state.closingConfirmed) return;
    state.closingConfirmed = true;
    button.disabled = true;
    updateSendControls();
    try {
      await saveCurrentIfDirty();
      pulseConfirm(button);
      const result = await apiRequest("/api/finish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: action, background: bgChoice || "" }),
      });
      closeFinishedReview(`${result.message || "Review saved."} You can close this tab if it stays open.`);
    } catch (err) {
      state.closingConfirmed = false;
      button.disabled = false;
      updateSendControls();
      if (elements.feedbackPanel.open) showStatus(elements.feedbackStatus, err.message, "error");
      else showStatus(elements.globalStatus, err.message, "error");
    }
  }

  function sendUnavailable() {
    return state.loadingDrafts || state.closingConfirmed || state.busy || state.checkingReplies || state.updatingAttachments;
  }

  function openConfirmModal(approved, single) {
    if (approved.length === 0 || sendUnavailable()) return;
    state.sendSelection = approved.map(({ listing_id, to_email, subject, body, reply_to_message_id, attachments }) => ({
      listing_id, to_email, subject, body, reply_to_message_id, attachments,
    }));
    state.sendSingle = single;
    elements.sendProgress.hidden = true;
    elements.confirmTitle.textContent = single ? "Send This Email?" : "Send Approved Emails?";
    elements.btnConfirmCancel.textContent = "Cancel";
    elements.btnConfirmSend.hidden = false;
    elements.btnConfirmSend.textContent = "Send Now";

    const missingEmail = approved.filter(function (draft) {
      return !(draft.to_email || "").trim();
    });
    elements.confirmList.textContent = "";
    elements.confirmList.hidden = false;
    approved.forEach(function (draft) {
      const li = createNode("li", {}, [
        createNode("span", { text: `${draft.dealer_name || draft.listing_id}: ${draft.subject || ""}` }),
        createNode("small", { text: draft.to_email || "Missing recipient email" }),
        ...(draft.attachments?.length ? [createNode("small", { text: `Included files: ${draft.attachments.map(file => file.name).join(", ")}` })] : []),
        createNode("span", { class: "status-tag send-row-status", hidden: true }),
      ]);
      li.dataset.listingId = draft.listing_id;
      elements.confirmList.appendChild(li);
    });

    if (!state.account.connected) {
      elements.confirmDesc.textContent = "Connect your dedicated car-shopping email in Email Setup above before sending directly, or use Open in Gmail Web inside More options (no app passcode needed).";
      elements.btnConfirmSend.disabled = true;
    } else if (missingEmail.length > 0) {
      elements.confirmDesc.textContent = "One or more approved drafts still need a dealer email address. Click Open Listing or Dealer Contact Form above to find the link or skip web-form dealers.";
      elements.btnConfirmSend.disabled = true;
    } else {
      const outgoing = new Set(approved.map(function (draft) {
        return draft.followup_source_id || draft.reply_to_message_id
          ? `reply:${draft.listing_id}`
          : `initial:${draft.to_email.trim().toLowerCase()}`;
      }));
      const count = outgoing.size;
      elements.confirmDesc.textContent = single
        ? "Send Now sends only this email. Other approved drafts stay in review."
        : `Send ${count} ${count === 1 ? "email" : "emails"} covering ${approved.length} approved ${approved.length === 1 ? "draft" : "drafts"}.`;
      elements.btnConfirmSend.disabled = false;
    }

    elements.mainWorkspace.setAttribute("inert", "");
    elements.confirmDialog.showModal();
  }

  function updateSendControls() {
    const draft = state.drafts[state.selectedIndex];
    const unsent = draft && draft.status !== "sent" && !draft.email_attempt_id;
    const canSend = unsent && draft.status !== "skipped" && elements.fieldTo.value.trim();
    elements.btnApprove.hidden = !unsent;
    elements.btnGmailWeb.hidden = !canSend || Boolean(draft.attachments?.length);
    elements.btnMarkSent.hidden = !unsent;
    elements.btnCopyFormatted.hidden = !unsent;
    elements.btnApproveSend.hidden = !canSend;
    elements.btnApproveSend.disabled = sendUnavailable() || Boolean(elements.fieldAiNote.value.trim());
    elements.btnSendApproved.disabled = sendUnavailable();
    elements.btnCheckReplies.disabled = state.loadingDrafts || state.checkingReplies;
    elements.addAttachment.hidden = !canSend;
    elements.addAttachment.disabled = state.updatingAttachments;
    elements.btnApprove.disabled = state.updatingAttachments || !unsent || isActiveListing(draft?.listing_id) || isQueuedListing(draft?.listing_id);
  }

  function renderSendProgress(items, active) {
    const rows = Array.from(elements.confirmList.children);
    let sent = 0;
    let sending = "";
    for (const row of rows) {
      const status = items[row.dataset.listingId] || (active ? "queued" : "not sent");
      const badge = row.lastElementChild;
      badge.hidden = false;
      badge.dataset.state = status === "sent" ? "sent" : status === "sending" ? "submitting" : "draft";
      badge.textContent = status[0].toUpperCase() + status.slice(1);
      if (status === "sent") sent += 1;
      if (status === "sending") sending = row.firstElementChild.textContent.split(":")[0];
    }
    elements.sendProgress.hidden = rows.length === 0;
    elements.sendProgress.max = Math.max(rows.length, 1);
    elements.sendProgress.value = sent;
    if (active) {
      const message = `${sent} of ${rows.length} drafts sent.${sending ? ` Sending to ${sending}.` : ""}`;
      if (elements.confirmDesc.textContent !== message) elements.confirmDesc.textContent = message;
      if (JSON.stringify(state.sendItems) !== JSON.stringify(items)) {
        state.sendItems = items;
        renderSidebar();
      }
    }
  }

  function showSendResult(message, tone) {
    showStatus(elements.sendStatus, message, tone);
    elements.confirmTitle.textContent = "Email Results";
    elements.confirmDesc.textContent = message;
    elements.btnConfirmSend.hidden = true;
    elements.btnConfirmCancel.textContent = "Done";
  }

  function closeConfirmModal() {
    if (state.busy) return;
    if (elements.confirmDialog.open) {
      elements.confirmDialog.close();
    }
    elements.mainWorkspace.removeAttribute("inert");
  }

  function updateMappingSubmitState(preview) {
    const missingReq = Array.isArray(preview.missing_required_fields) ? preview.missing_required_fields : [];
    const reqBoxes = Array.isArray(preview.required_checkboxes) ? preview.required_checkboxes : [];
    const needsConsentAck = reqBoxes.length > 0 && !elements.inputMappingConsent.checked;
    elements.btnMappingFillOnly.disabled = Boolean(missingReq.length > 0 || !preview.form_url);
    elements.mappingFillGuide.hidden = elements.btnMappingFillOnly.disabled;

    let blockReason = "";
    let tone = "warn";
    if (preview.access_denied) {
      blockReason = preview.auto_submit_block_reason || "Automatic send is disabled because this dealer site returned Access Denied to background requests.";
    } else if (preview.has_captcha) {
      blockReason = preview.auto_submit_block_reason || "Automatic send is disabled because this dealer requires a human-verification check (Cloudflare/CAPTCHA), which automated tools cannot bypass.";
    } else if (missingReq.length > 0) {
      blockReason = preview.auto_submit_block_reason || `Automatic send is disabled until required fields are filled: ${missingReq.join(", ")}.`;
    } else if (!preview.form_url) {
      blockReason = "Automatic send is disabled because no dealer contact page URL was found.";
    } else if (needsConsentAck) {
      blockReason = "Automatic send is waiting: check the required dealer consent box above to allow Fill & Submit.";
      tone = "info";
    }
    elements.btnMappingFillSubmit.disabled = Boolean(blockReason);
    elements.btnMappingFillSubmit.title = blockReason || "Run Chrome silently in the background, fill all mapped fields, submit, and confirm acceptance.";
    showStatus(elements.mappingBlockReason, blockReason, tone);
  }

  function renderMappingModalContent(draft, preview) {
    elements.mappingTitle.textContent = `Verify Form Mapping: ${draft.dealer_name || draft.listing_id}`;
    const missingReq = Array.isArray(preview.missing_required_fields) ? preview.missing_required_fields : [];
    const needsPhone = missingReq.some(function (m) {
      return m.toLowerCase().includes("phone");
    });
    elements.mappingDesc.textContent = preview.note || "Review every detected box and value below before opening Chrome.";
    elements.mappingPhoneBox.hidden = !needsPhone;
    elements.inputMappingPhone.value = state.contact.phone || "";
    elements.mappingTable.textContent = "";
    (preview.fields || []).forEach(function (item) {
      const metaText = formatRowLimitMeta(item) || "Optional";
      const row = createNode("div", { class: "mapping-row", "data-missing": String(Boolean(item.missing_required)) }, [
        createNode("div", { class: "mapping-row-head" }, [
          createNode("span", { class: "mapping-box-label", text: `Box: ${item.box_name || item.label || item.name}` }),
          createNode("span", { class: "mapping-meta", text: metaText }),
        ]),
        createNode("div", { class: "mapping-value", text: item.value || "" }),
      ]);
      elements.mappingTable.appendChild(row);
    });
    const reqBoxes = Array.isArray(preview.required_checkboxes) ? preview.required_checkboxes : [];
    elements.mappingConsentBox.hidden = reqBoxes.length === 0;
    elements.inputMappingConsent.checked = false;
    if (reqBoxes.length > 0) {
      elements.mappingConsentLabel.textContent = `Check required dealer consent box to allow Submit: ${(reqBoxes[0].label || "Required consent").slice(0, 180)}`;
    }
    updateMappingSubmitState(preview);
  }

  async function openMappingModal() {
    await saveCurrentIfDirty();
    const draft = state.drafts[state.selectedIndex];
    if (!draft) return;
    elements.mappingTitle.textContent = `Checking Form: ${draft.dealer_name || draft.listing_id}`;
    elements.mappingDesc.textContent = "Inspecting detected form boxes and character limits...";
    elements.mappingPhoneBox.hidden = true;
    elements.mappingConsentBox.hidden = true;
    showStatus(elements.mappingBlockReason, "", "info");
    elements.mappingFillGuide.hidden = true;
    elements.mappingTable.textContent = "";
    elements.btnMappingFillOnly.disabled = true;
    elements.btnMappingFillSubmit.disabled = true;
    elements.mainWorkspace.setAttribute("inert", "");
    elements.mappingDialog.showModal();
    try {
      const preview = await inspectDraftForm(state.selectedIndex);
      if (!preview) throw new Error("Unable to inspect this dealer form.");
      renderFormPreviewData(preview);
      renderMappingModalContent(draft, preview);
      if (!elements.mappingPhoneBox.hidden) {
        elements.inputMappingPhone.focus();
      }
    } catch (err) {
      elements.mappingDesc.textContent = err.message || "Form check failed.";
      elements.btnMappingFillOnly.disabled = false;
      elements.btnMappingFillSubmit.disabled = true;
    }
  }

  function closeMappingModal() {
    if (elements.mappingDialog.open) {
      elements.mappingDialog.close();
    }
    elements.mainWorkspace.removeAttribute("inert");
  }

  function toggleContactDrawer(forceState) {
    const nextOpen = typeof forceState === "boolean" ? forceState : elements.contactWrap.dataset.open !== "true";
    elements.contactWrap.dataset.open = String(nextOpen);
  }

  function toggleSetupDrawer(forceState) {
    const nextOpen = typeof forceState === "boolean" ? forceState : elements.setupWrap.dataset.open !== "true";
    elements.setupWrap.dataset.open = String(nextOpen);
  }

  function toggleMoreMenu(forceState) {
    const nextOpen = typeof forceState === "boolean" ? forceState : elements.moreDrawerWrap.dataset.open !== "true";
    elements.moreDrawerWrap.dataset.open = String(nextOpen);
    elements.btnMoreToggle.setAttribute("aria-expanded", String(nextOpen));
  }

  async function checkReplies() {
    if (!state.account.connected || state.loadingDrafts || state.checkingReplies || state.busy) return;
    state.checkingReplies = true;
    elements.btnCheckReplies.disabled = true;
    elements.inboxStatus.hidden = false;
    elements.inboxStatus.dataset.tone = "info";
    elements.inboxStatus.textContent = "Checking Sent and inbox...";
    updateSendControls();
    const selectedAtStart = state.drafts[state.selectedIndex]?.listing_id;
    const priorDrafts = new Map(state.drafts.map(draft => [draft.listing_id, draft]));
    try {
      const res = await apiRequest("/api/replies/check", { method: "POST", body: "{}" }, 0);
      const incoming = new Map(res.drafts.map(draft => [draft.listing_id, draft]));
      state.drafts = state.drafts.map(function (current) {
        const scanned = incoming.get(current.listing_id);
        if (!scanned) return current;
        if (current.status === "sent" && scanned.status === "draft" && scanned.followup_source_id) return scanned;
        if (current.status === "draft" && scanned.status === "sent") return scanned;
        const merged = { ...current };
        for (const key of ["reply_history", "last_reply", "buyer_reply_history", "buyer_reply"]) merged[key] = scanned[key];
        if (current.status === "sent" && scanned.status === "sent" && !state.dirty) {
          merged.reply_to_message_id = scanned.reply_to_message_id;
          merged.to_email = scanned.to_email;
          merged.review_plan = scanned.review_plan;
        }
        const answered = merged.buyer_reply_history?.some(reply => reply.responded_to === current.followup_source_id);
        if (answered) merged.approved = false;
        return merged;
      });
      state.negotiation = res.negotiation || state.negotiation;
      const review = state.drafts.filter(draft => draft.status === "sent" && hasReplyToReview(draft)).length;
      elements.inboxStatus.textContent = res.message + (review ? ` ${review} to review.` : "");
      const selected = state.drafts[state.selectedIndex];
      if (!state.dirty && !elements.feedbackPanel.open && selected?.listing_id === selectedAtStart) {
        const ready = reviewOrder().find(({ draft }) => draft.status === "draft" && !draft.approved && draft.followup_source_id);
        if (ready && (selected?.status === "sent" || priorDrafts.get(ready.draft.listing_id)?.status === "sent")) {
          state.selectedIndex = ready.index;
        }
      }
      renderAccount();
      renderSidebar();
      if (!state.dirty && !elements.feedbackPanel.open) renderEditor();
      pulseConfirm(elements.btnCheckReplies);
    } catch (err) {
      elements.inboxStatus.dataset.tone = "error";
      elements.inboxStatus.textContent = err.message;
    } finally {
      state.checkingReplies = false;
      elements.btnCheckReplies.disabled = false;
      updateSendControls();
    }
  }

  function attachmentUrl(listingId, fileId) {
    const params = new URLSearchParams({ listing_id: listingId });
    if (fileId) params.set("file", fileId);
    return `/api/attachments?${params.toString()}`;
  }

  function previewLink(listingId, id, name, filename = name) {
    const href = attachmentUrl(listingId, id);
    const link = createNode("a", { class: "link-btn", href, target: "_blank", rel: "noopener", text: name });
    link.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const isText = filename.toLowerCase().endsWith(".txt");
      elements.filePreviewTitle.textContent = name;
      elements.filePreviewFrame.hidden = isText;
      elements.filePreviewText.hidden = !isText;
      elements.filePreviewExternal.href = href;
      elements.filePreviewDialog.showModal();
      if (!isText) {
        elements.filePreviewFrame.src = href;
        return;
      }
      elements.filePreviewText.textContent = "Loading file...";
      fetch(href).then(response => {
        if (!response.ok) throw new Error("Could not open this attachment.");
        return response.text();
      }).then(content => {
        if (elements.filePreviewExternal.getAttribute("href") === href) elements.filePreviewText.textContent = content;
      }).catch(error => {
        if (elements.filePreviewExternal.getAttribute("href") === href) elements.filePreviewText.textContent = error.message;
      });
    });
    return link;
  }

  function renderAttachments(draft) {
    const id = draft.listing_id;
    const outgoing = draft.attachments || [];
    elements.outgoingFiles.replaceChildren();
    for (const [index, file] of outgoing.entries()) {
      const row = createNode("li", {}, [previewLink(id, file.id, file.name)]);
      if (draft.status !== "sent" && draft.status !== "skipped" && !draft.email_attempt_id) {
        const remove = makeButton(`remove-attachment-${index}`, "Remove...", `Confirm removal of ${file.name} from this email`, "ui-btn-subtle", "frequent");
        remove.setAttribute("aria-haspopup", "dialog");
        remove.addEventListener("click", () => {
          elements.confirmFileRemoveDialog.dataset.listingId = id;
          elements.confirmFileRemoveDialog.dataset.fileId = file.id;
          elements.fileRemoveTitle.textContent = `Remove ${file.name}?`;
          elements.confirmFileRemoveDialog.showModal();
          elements.fileRemoveKeep.focus();
        });
        row.appendChild(remove);
      }
      elements.outgoingFiles.appendChild(row);
    }
    elements.attachmentSection.hidden = !outgoing.length && elements.addAttachment.hidden;
    elements.receivedFiles.hidden = true;
    elements.incomingFiles.replaceChildren();
    if (!draft.reply_history?.length) return;
    apiRequest(attachmentUrl(id), { method: "GET" }).then(result => {
      if (state.drafts[state.selectedIndex]?.listing_id !== id || !result.received.length) return;
      elements.reviewContext.hidden = false;
      elements.receivedFiles.hidden = false;
      elements.incomingFiles.replaceChildren(...result.received.map((name, index) => createNode("li", {}, [
        previewLink(id, name, `Dealer file ${index + 1} (${name.split(".").at(-1).toUpperCase()})`, name),
      ])));
    }).catch(error => {
      if (state.drafts[state.selectedIndex]?.listing_id === id) showStatus(elements.attachmentStatus, error.message, "error");
    });
  }

  async function changeAttachments(listingId, request, file) {
    if (state.updatingAttachments) return;
    state.updatingAttachments = true;
    updateSendControls();
    showStatus(elements.attachmentStatus, file ? "Attaching file..." : "Removing attachment...", "info");
    try {
      if (file && (!file.size || file.size > 8 * 1024 * 1024)) throw new Error("Choose a file between 1 byte and 8 MB.");
      await saveCurrentIfDirty();
      if (file) {
        request.filename = file.name;
        request.content = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
          reader.onerror = () => reject(new Error("Could not read the selected file."));
          reader.readAsDataURL(file);
        });
      }
      const res = await apiRequest("/api/attachments", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ listing_id: listingId, ...request }),
      });
      const index = state.drafts.findIndex(draft => draft.listing_id === listingId);
      if (index < 0) return;
      state.drafts[index] = res.draft;
      renderSidebar();
      if (index === state.selectedIndex) {
        if (state.dirty) renderAttachments(res.draft);
        else renderEditor();
        showStatus(elements.attachmentStatus, file ? "File attached. Review again before sending." : "File removed. Review again before sending.", "success");
        pulseConfirm(elements.addAttachment);
      }
    } catch (error) {
      showStatus(elements.attachmentStatus, error.message, "error");
    } finally {
      state.updatingAttachments = false;
      updateSendControls();
    }
  }

  function bindEvents() {
    elements.fileRemoveKeep.addEventListener("click", () => elements.confirmFileRemoveDialog.close());
    elements.fileRemoveConfirm.addEventListener("click", () => {
      const { listingId, fileId } = elements.confirmFileRemoveDialog.dataset;
      elements.confirmFileRemoveDialog.close();
      void changeAttachments(listingId, { remove: fileId });
    });
    elements.filePreviewDone.addEventListener("click", () => elements.filePreviewDialog.close());
    elements.filePreviewDialog.addEventListener("close", () => elements.filePreviewFrame.removeAttribute("src"));
    elements.addAttachment.addEventListener("click", () => elements.attachmentInput.click());
    elements.attachmentInput.addEventListener("change", () => {
      const file = elements.attachmentInput.files[0];
      elements.attachmentInput.value = "";
      const draft = state.drafts[state.selectedIndex];
      if (file && draft) void changeAttachments(draft.listing_id, {}, file);
    });
    [elements.linkListing, elements.linkDealerContact, elements.formUrlLink].forEach(function (anchor) {
      anchor.addEventListener("click", async function (event) {
        const href = anchor.getAttribute("href") || "";
        if (!href.startsWith("https://")) return;
        event.preventDefault();
        await openExternalUrl(href, "");
      });
    });

    [elements.fieldTo, elements.fieldSubject, elements.fieldBody, elements.fieldAiNote].forEach(function (input) {
      input.addEventListener("input", function () {
        state.dirty = true;
        if (input === elements.fieldAiNote) updateFeedbackSave();
        if (input === elements.fieldTo) {
          const hasTo = Boolean(elements.fieldTo.value.trim());
          elements.missingEmailHint.hidden = hasTo;
          elements.formPreviewCard.hidden = hasTo;
          renderAccount();
        }
        updateSendControls();
      });
    });

    elements.btnFeedback.addEventListener("click", function () {
      const draft = state.drafts[state.selectedIndex];
      if (!draft || ["sent", "skipped"].includes(draft.status) || elements.feedbackPanel.open) return;
      elements.feedbackTitle.textContent = `Feedback for ${draft.dealer_name || "this draft"}`;
      showStatus(elements.feedbackStatus, elements.feedbackHelp, "info");
      updateFeedbackSave();
      elements.feedbackPanel.showModal();
      elements.fieldAiNote.focus();
    });
    elements.btnFeedbackReturn.addEventListener("click", () => elements.feedbackPanel.close());
    elements.feedbackPanel.addEventListener("cancel", event => {
      if (elements.fieldAiNote.disabled) event.preventDefault();
    });
    elements.btnFeedbackSave.addEventListener("click", async () => {
      if (elements.btnFeedbackSave.disabled) return;
      elements.fieldAiNote.disabled = true;
      elements.btnFeedbackReturn.disabled = true;
      updateFeedbackSave();
      try {
        const saved = await saveDraftToServer({ approved: false });
        elements.feedbackPanel.close();
        showStatus(elements.sendStatus, saved.ai_revision_note ? "Note saved. Choose another draft or send all feedback when ready." : "Note cleared.", "success");
        pulseConfirm(elements.btnFeedback);
        elements.btnFeedback.focus();
      } catch (error) {
        showStatus(elements.feedbackStatus, error.message, "error");
      } finally {
        elements.fieldAiNote.disabled = false;
        elements.btnFeedbackReturn.disabled = false;
        updateFeedbackSave();
        if (elements.feedbackPanel.open) elements.fieldAiNote.focus();
      }
    });

    elements.btnToggleContact.addEventListener("click", function () {
      toggleContactDrawer();
      elements.btnHideContact.focus();
    });

    elements.btnHideContact.addEventListener("click", function () {
      toggleContactDrawer(false);
    });

    function updateContactStateFromInputs() {
      state.contact.first_name = elements.inputFirstName.value.trim();
      state.contact.last_name = elements.inputLastName.value.trim();
      state.contact.email = elements.inputContactEmail.value.trim();
      state.contact.phone = elements.inputContactPhone.value.trim();
      state.contact.omit_phone_in_text = Boolean(elements.inputOmitPhoneText.checked);
      state.contact.phone_only_if_required = Boolean(elements.inputPhoneOnlyRequired.checked);
      const fullName = `${state.contact.first_name} ${state.contact.last_name}`.trim() || "[Your Name]";
      const signoffPhone = state.contact.omit_phone_in_text ? "" : state.contact.phone;
      const signoffBlock = signoffPhone ? `$1\n${fullName}\n${signoffPhone}\n` : `$1\n${fullName}\n`;
      const updatedBody = elements.fieldBody.value.replace(/(Best,|Thank you,)\s*\n[^\n]*(?:\n[^\n]+)?\s*$/, signoffBlock);
      if (updatedBody !== elements.fieldBody.value) {
        elements.fieldBody.value = updatedBody;
        if (state.drafts[state.selectedIndex]) {
          state.drafts[state.selectedIndex].body = updatedBody;
        }
        state.dirty = true;
      }
      state.formPreviews = {};
      const currentDraft = state.drafts[state.selectedIndex];
      if (currentDraft && !(currentDraft.to_email || "").trim() && currentDraft.status !== "sent") {
        loadAndRenderFormPreview(state.selectedIndex);
      }
    }

    async function persistContactProfile(statusMsg) {
      elements.btnSaveContact.disabled = true;
      try {
        const res = await apiRequest("/api/contact/update", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            first_name: elements.inputFirstName.value.trim(),
            last_name: elements.inputLastName.value.trim(),
            email: elements.inputContactEmail.value.trim(),
            phone: elements.inputContactPhone.value.trim(),
            omit_phone_in_text: Boolean(elements.inputOmitPhoneText.checked),
            phone_only_if_required: Boolean(elements.inputPhoneOnlyRequired.checked),
          }),
        });
        state.contact = res.contact;
        state.drafts = res.drafts;
        state.formPreviews = {};
        renderContactFields();
        renderAccount();
        renderSidebar();
        renderEditor();
        pulseConfirm(elements.btnSaveContact);
        showStatus(elements.contactStatus, statusMsg, "success");
      } catch (err) {
        showStatus(elements.contactStatus, err.message, "error");
      } finally {
        elements.btnSaveContact.disabled = false;
      }
    }

    [elements.inputFirstName, elements.inputLastName, elements.inputContactEmail, elements.inputContactPhone].forEach(function (inp) {
      inp.addEventListener("input", updateContactStateFromInputs);
    });

    [elements.inputOmitPhoneText, elements.inputPhoneOnlyRequired].forEach(function (chk) {
      chk.addEventListener("change", function () {
        updateContactStateFromInputs();
        persistContactProfile("Saved updated phone preferences for messages and dealer forms.");
      });
    });

    elements.contactForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      await persistContactProfile("Saved your name, email, phone, and privacy preferences.");
    });

    async function skipCurrentDraft(closeMappingFirst) {
      if (closeMappingFirst) {
        closeMappingModal();
      }
      await saveDraftToServer({ approved: false, status: "skipped" });
      pulseConfirm(elements.btnSkip);
      advanceToNextPending();
    }

    async function fillOnlyDraftInBrowser(targetIndex, formHref, consentAcknowledged) {
      const targetDraft = state.drafts[targetIndex];
      if (!targetDraft) return;
      elements.btnApprove.disabled = true;
      elements.btnApprove.textContent = "Opening & Filling...";
      showStatus(
        elements.globalStatus,
        `Opening Chrome for ${targetDraft.dealer_name || "dealer"}... Focus the browser window, wait ~10 seconds for the page to navigate and pre-fill, then click Submit.`,
        "info"
      );
      try {
        const res = await apiRequest("/api/form/fill", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            index: targetIndex,
            form_url: formHref,
            submit: false,
            consent_acknowledged: Boolean(consentAcknowledged),
          }),
        });
        if (res.draft) {
          state.drafts[targetIndex] = res.draft;
        }
        if (Array.isArray(res.watching)) {
          state.queue.watching = res.watching;
          renderQueueBar();
          if (res.watching.length > 0) ensureQueuePolling();
        }
        if (targetDraft.listing_id) {
          state.submitNotes[targetDraft.listing_id] = res.message || "";
        }
        renderSidebar();
        renderEditor();
        pulseConfirm(elements.btnApprove);
        showStatus(elements.globalStatus, res.message, res.submitted ? "success" : res.has_captcha ? "info" : "success");
      } catch (err) {
        showStatus(elements.globalStatus, err.message, "error");
      } finally {
        renderEditor();
      }
    }

    async function enqueueBackgroundSubmit(targetIndex, formHref, consentAcknowledged) {
      const targetDraft = state.drafts[targetIndex];
      if (!targetDraft || !targetDraft.listing_id) return;
      try {
        const data = await apiRequest("/api/form/queue", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            index: targetIndex,
            form_url: formHref,
            consent_acknowledged: Boolean(consentAcknowledged),
          }),
        });
        applyServerQueue(data.queue, data.drafts);
        advanceToNextPending();
        const totalWaiting = (state.queue.queued ? state.queue.queued.length : 0) + (state.queue.active ? 1 : 0);
        showStatus(
          elements.globalStatus,
          `Queued ${targetDraft.dealer_name || "dealer"} for background submission (${totalWaiting} active). You can move to the next dealer or close to continue in background.`,
          "info"
        );
      } catch (err) {
        showStatus(elements.globalStatus, err.message || "Failed to queue background submission.", "error");
      }
    }

    elements.btnStopActive.addEventListener("click", async function () {
      const active = state.queue.active;
      if (!active) return;
      elements.btnStopActive.disabled = true;
      try {
        const data = await apiRequest("/api/form/queue/cancel", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ listing_id: active.listing_id, mark_skipped: false }),
        });
        applyServerQueue(data.queue, data.drafts);
        showStatus(elements.globalStatus, `Stopped waiting on ${active.dealer_name}. Moving to next queued dealer.`, "info");
      } catch (err) {
        showStatus(elements.globalStatus, err.message, "error");
      } finally {
        elements.btnStopActive.disabled = false;
      }
    });

    elements.btnInspectAllForms.addEventListener("click", function () {
      toggleMoreMenu(false);
      inspectAllFormsInBackground(true);
    });

    elements.btnOpenManualBatch.addEventListener("click", async function () {
      const batch = pendingManualBatchDrafts().slice(0, 5);
      if (batch.length === 0) return;
      elements.btnOpenManualBatch.disabled = true;
      elements.btnOpenManualBatch.textContent = `Opening ${batch.length} Tabs...`;
      showStatus(
        elements.globalStatus,
        `Opening ${batch.length} dealer form tabs in Chrome to save RAM... Each tab will auto-fill in the background.`,
        "info"
      );
      try {
        const res = await apiRequest("/api/form/open-manual-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            limit: 5,
            listing_ids: batch.map(function (d) { return d.listing_id; }),
          }),
        });
        applyServerQueue(res.queue, null, null);
        pulseConfirm(elements.btnOpenManualBatch);
        showStatus(elements.globalStatus, res.message, "success");
      } catch (err) {
        showStatus(elements.globalStatus, err.message || "Could not open form tabs.", "error");
      } finally {
        elements.btnOpenManualBatch.disabled = false;
        renderSidebar();
      }
    });

    elements.btnMappingSkip.addEventListener("click", function () {
      skipCurrentDraft(true);
    });

    elements.btnMappingCancel.addEventListener("click", closeMappingModal);

    elements.btnMappingMarkSent.addEventListener("click", async function () {
      closeMappingModal();
      await saveDraftToServer({ status: "sent", approved: false });
      pulseConfirm(elements.btnMarkSent);
      showStatus(elements.globalStatus, "Marked current draft as sent manually and recorded receipt.", "success");
      advanceToNextPending();
    });

    elements.btnMappingSavePhone.addEventListener("click", async function () {
      const phone = elements.inputMappingPhone.value.trim();
      if (!phone) {
        elements.inputMappingPhone.focus();
        return;
      }
      elements.btnMappingSavePhone.disabled = true;
      try {
        const res = await apiRequest("/api/contact/update", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            first_name: state.contact.first_name,
            last_name: state.contact.last_name,
            email: state.contact.email,
            phone: phone,
            omit_phone_in_text: Boolean(state.contact.omit_phone_in_text),
            phone_only_if_required: Boolean(state.contact.phone_only_if_required),
          }),
        });
        state.contact = res.contact;
        state.drafts = res.drafts;
        state.formPreviews = {};
        renderContactFields();
        renderSidebar();
        renderEditor();
        const preview = await inspectDraftForm(state.selectedIndex);
        if (preview) {
          renderFormPreviewData(preview);
          renderMappingModalContent(state.drafts[state.selectedIndex], preview);
        }
      } finally {
        elements.btnMappingSavePhone.disabled = false;
      }
    });

    elements.inputMappingConsent.addEventListener("change", function () {
      const currentDraft = state.drafts[state.selectedIndex];
      if (!currentDraft) return;
      const preview = state.formPreviews[formCacheKey(currentDraft)];
      if (!preview) return;
      updateMappingSubmitState(preview);
    });

    elements.btnMappingFillOnly.addEventListener("click", async function () {
      const targetIndex = state.selectedIndex;
      const formHref = elements.formUrlLink.hidden ? "" : elements.formUrlLink.getAttribute("href");
      const consentAck = Boolean(elements.inputMappingConsent.checked);
      closeMappingModal();
      await saveDraftToServer({ approved: true, status: "draft" }, targetIndex);
      await fillOnlyDraftInBrowser(targetIndex, formHref, consentAck);
    });

    elements.btnMappingFillSubmit.addEventListener("click", async function () {
      const targetIndex = state.selectedIndex;
      const formHref = elements.formUrlLink.hidden ? "" : elements.formUrlLink.getAttribute("href");
      const consentAck = Boolean(elements.inputMappingConsent.checked);
      closeMappingModal();
      await saveDraftToServer({ approved: true, status: "draft" }, targetIndex);
      enqueueBackgroundSubmit(targetIndex, formHref, consentAck);
    });

    elements.btnCheckReplies.addEventListener("click", checkReplies);

    elements.btnToggleSetup.addEventListener("click", function () {
      toggleSetupDrawer();
      elements.btnHideSetup.focus();
    });

    elements.btnHideSetup.addEventListener("click", function () {
      toggleSetupDrawer(false);
    });

    elements.btnMoreToggle.addEventListener("click", function () {
      toggleMoreMenu();
    });

    elements.btnTheme.addEventListener("click", function () {
      const current = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = current;
      pulseConfirm(elements.btnTheme);
    });

    elements.btnOpenGmailSignup.addEventListener("click", async function () {
      toggleSetupDrawer(true);
      pulseConfirm(elements.btnOpenGmailSignup);
      await openExternalUrl(
        "https://accounts.google.com/SignUp",
        "Opened Google account creation in your browser. After creating it, enter that address and an app passcode below, or send from Gmail Web under More options."
      );
    });

    elements.btnOpenOutlookSignup.addEventListener("click", async function () {
      toggleSetupDrawer(true);
      pulseConfirm(elements.btnOpenOutlookSignup);
      await openExternalUrl(
        "https://signup.live.com/",
        "Opened Outlook account creation in your browser. After creating it, enter that address and passcode below."
      );
    });

    elements.btnOpenTwoStep.addEventListener("click", async function () {
      const addr = elements.inputEmail.value.toLowerCase();
      let twoStepUrl = "https://myaccount.google.com/signinoptions/twosv";
      if (addr.includes("outlook") || addr.includes("hotmail") || addr.includes("live.com")) {
        twoStepUrl = "https://account.live.com/proofs/Manage";
      } else if (addr.includes("yahoo")) {
        twoStepUrl = "https://login.yahoo.com/account/security";
      } else if (addr.includes("icloud") || addr.includes("me.com")) {
        twoStepUrl = "https://account.apple.com/account/manage";
      }
      pulseConfirm(elements.btnOpenTwoStep);
      await openExternalUrl(
        twoStepUrl,
        "Opened 2-Step Verification settings. Enable it there before opening Get App Passcode, or send directly via Open in Gmail Web under More options."
      );
    });

    elements.btnOpenAppPw.addEventListener("click", async function () {
      const addr = elements.inputEmail.value.toLowerCase();
      let targetUrl = "https://myaccount.google.com/apppasswords";
      if (addr.includes("outlook") || addr.includes("hotmail") || addr.includes("live.com")) {
        targetUrl = "https://account.live.com/proofs/Manage";
      } else if (addr.includes("yahoo")) {
        targetUrl = "https://login.yahoo.com/account/security";
      } else if (addr.includes("icloud") || addr.includes("me.com")) {
        targetUrl = "https://account.apple.com/account/manage";
      }
      pulseConfirm(elements.btnOpenAppPw);
      await openExternalUrl(targetUrl, "Opened your email security page so you can generate an app passcode.");
    });

    elements.connectForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      elements.btnConnectSubmit.disabled = true;
      elements.btnConnectSubmit.textContent = "Verifying...";
      showStatus(elements.setupStatus, "Testing sign-in with your mail provider...", "info");
      try {
        const res = await apiRequest("/api/account/connect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: elements.inputEmail.value.trim(),
            password: elements.inputPassword.value,
          }),
        });
        state.account = res.account;
        renderAccount();
        pulseConfirm(elements.btnConnectSubmit);
        showStatus(elements.setupStatus, `Signed in as ${res.account.email}. Ready to send approved drafts.`, "success");
        void checkReplies();
      } catch (err) {
        showStatus(elements.setupStatus, err.message, "error");
      } finally {
        elements.btnConnectSubmit.disabled = false;
        elements.btnConnectSubmit.textContent = "Verify & Connect";
      }
    });

    elements.btnSaveDraft.addEventListener("click", async function () {
      await saveDraftToServer({});
      pulseConfirm(elements.btnSaveDraft);
      showStatus(elements.globalStatus, "Saved draft edits.", "success");
    });

    elements.btnApprove.addEventListener("click", async function () {
      if (state.updatingAttachments) return;
      const current = state.drafts[state.selectedIndex];
      const isFormOnly = current && !(elements.fieldTo.value || "").trim();
      if (isFormOnly) {
        await openMappingModal();
      } else {
        const draft = await saveDraftToServer({ approved: true, status: "draft" });
        if (!draft?.approved) {
          showStatus(elements.globalStatus, "Revision notes saved. Apply them before approving this draft.", "info");
          return;
        }
        pulseConfirm(elements.btnApprove);
        advanceToNextPending();
      }
    });

    elements.btnApproveSend.addEventListener("click", async function () {
      const index = state.selectedIndex;
      elements.btnApproveSend.disabled = true;
      try {
        await saveCurrentIfDirty();
        if (index === state.selectedIndex) openConfirmModal([state.drafts[index]], true);
      } catch (err) {
        showStatus(elements.sendStatus, err.message, "error");
      } finally {
        updateSendControls();
      }
    });

    elements.btnSkip.addEventListener("click", function () {
      skipCurrentDraft(false);
    });

    elements.btnApproveAll.addEventListener("click", async function () {
      await saveCurrentIfDirty();
      const data = await apiRequest("/api/draft/approve-all", { method: "POST" });
      state.drafts = data.drafts;
      renderSidebar();
      renderEditor();
      pulseConfirm(elements.btnApproveAll);
    });

    elements.btnSendApproved.addEventListener("click", async function () {
      try {
        await saveCurrentIfDirty();
        const approved = state.drafts.filter(draft => draft.approved && draft.status !== "sent" && draft.status !== "skipped" && (draft.to_email || "").trim());
        openConfirmModal(approved, false);
      } catch (err) {
        showStatus(elements.sendStatus, err.message, "error");
      }
    });

    elements.btnConfirmCancel.addEventListener("click", closeConfirmModal);

    elements.btnConfirmSend.addEventListener("click", async function () {
      if (state.busy) return;
      state.busy = true;
      elements.btnSendApproved.disabled = true;
      elements.btnConfirmSend.disabled = true;
      elements.btnConfirmCancel.hidden = true;
      elements.btnConfirmSend.textContent = "Sending...";
      elements.confirmTitle.textContent = "Sending Emails";
      renderSendProgress({}, true);
      let polling = false;
      const timer = setInterval(async function () {
        if (polling) return;
        polling = true;
        try {
          const progress = await apiRequest("/api/send-progress", { method: "GET" }, 2000);
          if (state.busy && progress.running) renderSendProgress(progress.items, true);
        } catch (_err) {
          // The send request still owns the final receipt.
        } finally {
          polling = false;
        }
      }, 250);
      const previouslySent = new Set(state.drafts.filter(draft => draft.status === "sent").map(draft => draft.listing_id));
      try {
        const res = await apiRequest("/api/send-approved", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ drafts: state.sendSelection, approve_and_send: state.sendSingle }),
        }, 0);
        state.drafts = res.drafts;
        renderSendProgress(res.items, false);
        if (!res.warning) pulseConfirm(elements.sendProgress);
        showSendResult([res.message, res.warning].filter(Boolean).join(" "), res.warning ? "error" : "success");
      } catch (error) {
        elements.confirmDesc.textContent = "Checking saved delivery status...";
        try {
          const data = await apiRequest("/api/state", { method: "GET" }, 0);
          state.drafts = data.drafts;
          const confirmed = state.drafts.filter(draft => draft.status === "sent" && !previouslySent.has(draft.listing_id));
          renderSendProgress(Object.fromEntries(confirmed.map(draft => [draft.listing_id, "sent"])), false);
          showSendResult(`${error.message} ${confirmed.length} newly marked sent. Check Sent before retrying any unconfirmed drafts.`, "info");
        } catch (_stateError) {
          showSendResult("Couldn't confirm delivery. Reopen review and check Sent before retrying.", "error");
        }
      } finally {
        clearInterval(timer);
        state.sendItems = {};
        state.busy = false;
        renderAccount();
        renderSidebar();
        renderEditor();
        elements.btnConfirmCancel.hidden = false;
        elements.btnConfirmCancel.focus();
      }
    });

    elements.btnGmailWeb.addEventListener("click", async function () {
      await saveCurrentIfDirty();
      const draft = state.drafts[state.selectedIndex];
      if (!draft || draft.status === "sent" || draft.status === "skipped" || draft.email_attempt_id || draft.attachments?.length) return;
      const params = new URLSearchParams({
        view: "cm",
        fs: "1",
        to: elements.fieldTo.value.trim(),
        su: elements.fieldSubject.value,
        body: elements.fieldBody.value,
      });
      await openExternalUrl(`https://mail.google.com/mail/?${params.toString()}`, "");
      toggleMoreMenu(false);
      showStatus(elements.globalStatus, `Opened ${draft.dealer_name || "dealer"} draft in Gmail Web.`, "info");
    });

    elements.btnCopyFormatted.addEventListener("click", async function () {
      const fullText = `Subject: ${elements.fieldSubject.value}\n\n${elements.fieldBody.value}`;
      await navigator.clipboard.writeText(fullText);
      toggleMoreMenu(false);
      showStatus(elements.globalStatus, "Copied formatted subject and message to clipboard.", "success");
    });

    elements.btnMarkSent.addEventListener("click", async function () {
      await saveDraftToServer({ status: "sent", approved: false });
      toggleMoreMenu(false);
      pulseConfirm(elements.btnMarkSent);
      showStatus(elements.globalStatus, "Marked current draft as sent manually and recorded receipt.", "success");
      advanceToNextPending();
    });

    elements.btnAiReviseClose.addEventListener("click", function () {
      finishAndClose("request_ai_edits", elements.btnAiReviseClose, "");
    });

    elements.btnDoneClose.addEventListener("click", function () {
      toggleMoreMenu(false);
      finishAndClose("done", elements.btnDoneClose, "");
    });

    elements.btnCloseTop.addEventListener("click", function () {
      finishAndClose("done", elements.btnCloseTop, "");
    });

    elements.btnCloseStay.addEventListener("click", closeCloseDialog);

    elements.btnCloseCancelAll.addEventListener("click", function () {
      finishAndClose(state.pendingCloseAction || "done", state.pendingCloseButton || elements.btnCloseCancelAll, "cancel");
    });

    elements.btnCloseContinue.addEventListener("click", function () {
      finishAndClose(state.pendingCloseAction || "done", state.pendingCloseButton || elements.btnCloseContinue, "continue");
    });

    window.addEventListener("beforeunload", function (event) {
      if (state.busy || (hasPendingQueue() && !state.closingConfirmed)) {
        event.preventDefault();
        event.returnValue = "";
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        if (state.busy && elements.confirmDialog.open) {
          event.preventDefault();
          return;
        }
        if (elements.closeDialog.open) {
          closeCloseDialog();
        } else if (elements.mappingDialog.open) {
          closeMappingModal();
        } else if (elements.confirmDialog.open) {
          closeConfirmModal();
        } else if (elements.moreDrawerWrap.dataset.open === "true") {
          toggleMoreMenu(false);
        }
      }
    });

    elements.confirmDialog.addEventListener("cancel", function (event) {
      if (state.busy) event.preventDefault();
    });

    elements.confirmDialog.addEventListener("close", function () {
      elements.mainWorkspace.removeAttribute("inert");
      if (elements.btnConfirmSend.hidden && !elements.sendStatus.hidden) {
        elements.sendStatus.scrollIntoView({ block: "nearest" });
      }
    });

    elements.mappingDialog.addEventListener("close", function () {
      elements.mainWorkspace.removeAttribute("inert");
    });

    elements.closeDialog.addEventListener("close", function () {
      elements.mainWorkspace.removeAttribute("inert");
    });
  }

  async function init() {
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      document.documentElement.dataset.theme = "dark";
    }
    bindEvents();
    const initialTag = document.getElementById("initial-state");
    if (initialTag && initialTag.textContent) {
      try {
        const preloaded = JSON.parse(initialTag.textContent);
        if (Array.isArray(preloaded.drafts)) {
          state.account = preloaded.account || state.account;
          state.contact = preloaded.contact || state.contact;
          state.drafts = preloaded.drafts;
          state.negotiation = preloaded.negotiation || null;
          state.liveFeedback = Boolean(preloaded.live_feedback);
          state.selectedIndex = reviewOrder()[0]?.index ?? 0;
          renderContactFields();
          renderAccount();
          applyServerQueue(preloaded.queue, preloaded.drafts);
        }
      } catch (_parseErr) {
        state.drafts = [];
      }
    }
    try {
      const data = await apiRequest("/api/state", { method: "GET" });
      state.account = data.account;
      state.contact = data.contact || state.contact;
      if (!state.dirty && !elements.feedbackPanel.open) {
        const selectedId = state.drafts[state.selectedIndex]?.listing_id;
        state.drafts = data.drafts;
        const index = state.drafts.findIndex(draft => draft.listing_id === selectedId);
        state.selectedIndex = index >= 0 ? index : (reviewOrder()[0]?.index ?? 0);
      }
      state.negotiation = data.negotiation || state.negotiation;
      applyFeedbackState(data);
      renderContactFields();
      renderAccount();
      applyServerQueue(data.queue, data.drafts, data);
      state.loadingDrafts = false;
      void checkReplies();
      if (hasPendingFormDrafts()) {
        void startBackgroundFormInspection(false);
      }
    } catch (err) {
      showStatus(elements.globalStatus, err.message, "error");
    } finally {
      updateSendControls();
    }
    if (window.EventSource) {
      const eventSource = new EventSource("/api/events");
      eventSource.addEventListener("feedback", function (event) {
        applyFeedbackState(JSON.parse(event.data));
      });
      eventSource.addEventListener("replace", () => finishAndClose("replaced", elements.btnCloseTop, "continue"));
      eventSource.addEventListener("close", function () {
        eventSource.close();
        closeFinishedReview();
      });
    } else {
      setInterval(async function () {
        try {
          const res = await fetch("/api/ping");
          if (!res.ok) return;
          const body = await res.json();
          if (Boolean(body.live_feedback) !== state.liveFeedback) applyFeedbackState(body);
          if (body.closing) {
            closeFinishedReview();
          }
        } catch (_err) {
          return;
        }
      }, 2000);
    }
  }

  init();
})();
