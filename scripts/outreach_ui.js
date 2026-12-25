(function () {
  "use strict";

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
    negotiation: null,
    queue: { running: false, active: null, queued: [], results: {} },
    pollTimer: null,
    seenResultTimes: {},
    submitNotes: {},
    closingConfirmed: false,
    pendingCloseAction: "done",
    pendingCloseButton: null,
    selectedIndex: 0,
    dirty: false,
    busy: false,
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

    const btnCheckReplies = makeButton("btn-check-replies", "Check Replies", "Check your car-shopping inbox for dealer quotes and replies", "ui-btn-subtle", "frequent");
    const btnToggleContact = makeButton("btn-toggle-contact", "Contact Info", "Edit your name, email, and phone used for forms", "ui-btn-subtle", "frequent");
    const btnToggleSetup = makeButton("btn-toggle-setup", "Email Setup", "Open or hide email account setup", "ui-btn-subtle", "frequent");
    const btnTheme = makeButton("btn-theme", "Theme", "Switch light or dark theme", "", "frequent");
    const btnCloseTop = makeButton("btn-close-top", "Done & Close", "Close review window and return to assistant", "", "frequent");

    const topbar = createNode("header", { class: "topbar" }, [
      createNode("div", { class: "topbar-title-group" }, [
        createNode("h1", { text: "Quote Email Review" }),
        accountPill,
      ]),
      createNode("div", { class: "topbar-actions" }, [btnCheckReplies, btnToggleContact, btnToggleSetup, btnTheme, btnCloseTop]),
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
    const btnApproveAll = makeButton("btn-approve-all", "Approve All", "Approve all unsent drafts with dealer emails", "ui-btn-subtle", "frequent");
    const draftList = createNode("div", { class: "draft-list ui-rubber-scroll", id: "draft-list", role: "listbox", "aria-label": "Email drafts" });

    const sidebar = createNode("aside", { class: "sidebar" }, [
      createNode("div", { class: "sidebar-head" }, [sidebarSummary, btnApproveAll]),
      draftList,
    ]);

    const globalStatus = createNode("div", { id: "global-status", class: "status-banner", role: "status", hidden: true });
    const queueBarText = createNode("span", { class: "queue-bar-text", id: "queue-bar-text", text: "" });
    const btnStopActive = makeButton("btn-stop-active", "Skip Frozen / Stop Current", "Abort the current submission if stalled and continue to next queued dealer", "", "frequent");
    const queueBar = createNode("div", { id: "queue-bar", class: "queue-bar", "data-stalled": "false", hidden: true }, [
      queueBarText,
      createNode("div", { class: "queue-bar-actions" }, [btnStopActive]),
    ]);
    const draftHeading = createNode("h2", { id: "draft-heading", text: "Select a draft" });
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
    const formPreviewGrid = createNode("div", { class: "form-preview-grid", id: "form-preview-grid" });
    const formPreviewCard = createNode("div", { class: "form-preview-card", id: "form-preview-card", hidden: true }, [
      createNode("div", { class: "form-preview-head" }, [
        createNode("div", { class: "form-preview-title" }, [formBadge, formUrlLink]),
      ]),
      formNote,
      formPreviewGrid,
    ]);

    const negotiationBanner = createNode("div", { id: "negotiation-banner", class: "status-banner", role: "status", hidden: true });
    const replyBadge = createNode("span", { class: "status-tag", id: "reply-badge", "data-state": "approved", text: "Dealer Reply" });
    const replyFromMeta = createNode("span", { class: "vehicle-meta", id: "reply-from-meta", text: "" });
    const btnComposeFollowup = makeButton(
      "btn-compose-followup",
      "Draft Counter / Follow-Up",
      "Load a smart follow-up or competing-quote counter into the editor for review",
      "ui-btn-subtle",
      "frequent"
    );
    const replySnippet = createNode("pre", { class: "reply-snippet", id: "reply-snippet", text: "" });
    const replyCard = createNode("div", { class: "reply-card", id: "reply-card", hidden: true }, [
      createNode("div", { class: "form-preview-head" }, [
        createNode("div", { class: "form-preview-title" }, [replyBadge, replyFromMeta]),
        btnComposeFollowup,
      ]),
      replySnippet,
    ]);

    const fieldSubject = createNode("input", { id: "field-subject", type: "text" });
    const fieldBody = createNode("textarea", { id: "field-body" });
    const fieldAiNote = createNode("input", {
      id: "field-ai-note",
      type: "text",
      placeholder: "Ask for a lower price target, firmer tone, or cash buyer note",
    });

    const editorPane = createNode("section", { class: "editor-pane ui-rubber-scroll", id: "editor-pane", "aria-live": "polite" }, [
      globalStatus,
      negotiationBanner,
      queueBar,
      createNode("div", { class: "vehicle-bar" }, [
        createNode("div", {}, [draftHeading, draftMeta]),
        createNode("div", { class: "link-row" }, [linkListing, linkDealerContact]),
      ]),
      replyCard,
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-to", title: fieldToTooltip, text: "To (Dealer Internet Sales Email)" }),
        fieldTo,
        missingEmailHint,
      ]),
      formPreviewCard,
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-subject", text: "Subject" }),
        fieldSubject,
      ]),
      createNode("div", { class: "field-group" }, [
        createNode("label", { for: "field-body", text: "Formatted Message" }),
        fieldBody,
      ]),
      createNode("div", { class: "ai-note-section" }, [
        createNode("div", { class: "field-group" }, [
          createNode("label", { for: "field-ai-note", text: "Ask AI for Revisions on This Draft (Optional)" }),
          fieldAiNote,
        ]),
      ]),
    ]);

    const mainWorkspace = createNode("main", { class: "workspace", id: "main-workspace" }, [sidebar, editorPane]);

    const btnApprove = makeButton("btn-approve", "Approve & Next", "Save edits and approve this draft", "ui-btn-primary", "frequent");
    const btnSkip = makeButton("btn-skip", "Skip Dealer", "Skip this dealer and move to the next draft", "", "frequent");
    const btnSaveDraft = makeButton("btn-save-draft", "Save Edits", "Save current edits without approving", "", "frequent");
    const btnAiReviseClose = makeButton("btn-ai-revise-close", "Send Notes to AI & Close", "Close window so AI applies requested revisions", "ui-btn-subtle", "rare");
    btnAiReviseClose.hidden = true;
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
        createNode("div", { class: "more-drawer-row" }, [btnInspectAllForms, btnGmailWeb, btnCopyFormatted, btnMarkSent, btnDoneClose]),
      ]),
    ]);

    const footerBar = createNode("footer", { class: "footer-bar" }, [
      createNode("div", { class: "footer-row" }, [
        createNode("div", { class: "footer-group" }, [btnApprove, btnSkip, btnSaveDraft]),
        createNode("div", { class: "footer-group" }, [btnAiReviseClose, btnSendApproved, btnMoreToggle]),
      ]),
      moreDrawerWrap,
    ]);

    const confirmDesc = createNode("p", { class: "setup-intro", id: "confirm-desc" });
    const confirmList = createNode("ul", { class: "modal-list", id: "confirm-list" });
    const btnConfirmCancel = makeButton("btn-confirm-cancel", "Cancel", "Cancel sending", "", "frequent");
    const btnConfirmSend = makeButton("btn-confirm-send", "Send Now", "Confirm and send approved emails", "ui-btn-primary", "rare");
    const confirmDialog = createNode("dialog", { class: "confirm-dialog ui-mask-reveal", id: "confirm-dialog", "aria-labelledby": "confirm-title" }, [
      createNode("h3", { id: "confirm-title", text: "Confirm Sending Approved Emails" }),
      confirmDesc,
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
    const btnMappingSkip = makeButton("btn-mapping-skip", "Skip Dealer", "Skip this dealer and move to next", "", "frequent");
    const btnMappingCancel = makeButton("btn-mapping-cancel", "Back to Edits", "Cancel and edit draft or contact details", "", "frequent");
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
    const mappingDialog = createNode("dialog", { class: "confirm-dialog mapping-dialog ui-mask-reveal", id: "mapping-dialog", "aria-labelledby": "mapping-title" }, [
      mappingTitle,
      mappingDesc,
      mappingPhoneBox,
      mappingTable,
      mappingConsentBox,
      createNode("div", { class: "modal-actions" }, [btnMappingSkip, btnMappingCancel, btnMappingFillOnly, btnMappingFillSubmit]),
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

    root.appendChild(topbar);
    root.appendChild(contactWrap);
    root.appendChild(setupWrap);
    root.appendChild(mainWorkspace);
    root.appendChild(footerBar);
    root.appendChild(confirmDialog);
    root.appendChild(mappingDialog);
    root.appendChild(closeDialog);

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
      formPreviewGrid: formPreviewGrid,
      negotiationBanner: negotiationBanner,
      replyCard: replyCard,
      replyBadge: replyBadge,
      replyFromMeta: replyFromMeta,
      replySnippet: replySnippet,
      btnComposeFollowup: btnComposeFollowup,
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
      fieldAiNote: fieldAiNote,
      btnApproveAll: btnApproveAll,
      btnApprove: btnApprove,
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
      btnMappingSkip: btnMappingSkip,
      btnMappingCancel: btnMappingCancel,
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
    const waitMs = timeoutMs || (url.includes("/api/form/fill") || url.includes("/api/form/inspect-all") ? 55000 : 20000);
    const timer = controller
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
        throw new Error("Dealer form request timed out.", { cause: err });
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
    if (draft.status === "sent") return "sent";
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
      queued: "Queued",
      revise: "AI Edit",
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

  function renderReplyCard(draft) {
    const lr = draft.last_reply;
    const showCard = Boolean(lr || draft.status === "sent");
    elements.replyCard.hidden = !showCard;
    if (!showCard) return;
    if (lr) {
      let badgeTxt = "Replied";
      let badgeState = "approved";
      if (lr.quoted_otd_usd) {
        badgeTxt = `Quoted OTD $${Math.round(Number(lr.quoted_otd_usd)).toLocaleString("en-US")}`;
      } else if (lr.reply_kind === "phone_deflection") {
        badgeTxt = "Asked for Phone Call";
        badgeState = "revise";
      } else {
        badgeTxt = "Confirmed / Preparing Quote";
        badgeState = "draft";
      }
      elements.replyBadge.textContent = badgeTxt;
      elements.replyBadge.dataset.state = badgeState;
      elements.replyFromMeta.textContent = [lr.from || "", lr.date || ""].filter(Boolean).join(" | ");
      elements.replySnippet.textContent = lr.snippet || lr.subject || "";
      elements.replySnippet.hidden = !(lr.snippet || lr.subject);
      elements.btnComposeFollowup.textContent = lr.reply_kind === "phone_deflection" ? "Draft Email-Only Reply" : "Draft Counter / Follow-Up";
    } else {
      elements.replyBadge.textContent = "Awaiting Dealer Reply";
      elements.replyBadge.dataset.state = "draft";
      elements.replyFromMeta.textContent = draft.sent_at ? `Sent ${draft.sent_at.slice(0, 10)}` : "Sent via dealer site";
      elements.replySnippet.textContent = "No reply matched in inbox yet. Click Check Replies above, or wait before sending follow-ups.";
      elements.replySnippet.hidden = false;
      elements.btnComposeFollowup.textContent = "Draft Follow-Up";
    }
  }

  function renderAccount() {
    const emailMode = hasEmailRecipients();
    elements.btnCheckReplies.hidden = !state.account.connected;
    elements.btnToggleSetup.hidden = !emailMode;
    elements.btnInspectAllForms.hidden = emailMode;
    elements.btnApproveAll.hidden = !emailMode;
    elements.btnSendApproved.hidden = !emailMode;
    elements.btnGmailWeb.hidden = !emailMode;

    if (!emailMode) {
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

  function renderSidebar() {
    elements.draftList.textContent = "";
    let approvedCount = 0;
    let reviseCount = 0;
    let sentCount = 0;

    state.drafts.forEach(function (draft, index) {
      const itemState = effectiveState(draft);
      if (itemState === "approved") approvedCount += 1;
      if (itemState === "revise") reviseCount += 1;
      if (itemState === "sent") sentCount += 1;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "draft-item";
      btn.dataset.frequency = "frequent";
      btn.dataset.selected = String(index === state.selectedIndex);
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

      const sub = document.createElement("span");
      sub.className = "draft-item-sub";
      const carName = draft.vehicle_label || draft.subject || draft.listing_id || "";
      sub.textContent = `${carName} | Est. OTD ${formatMoney(draft.asking_otd_usd)}`;

      btn.appendChild(top);
      btn.appendChild(sub);
      btn.addEventListener("click", async function () {
        await saveCurrentIfDirty();
        state.selectedIndex = index;
        renderSidebar();
        renderEditor();
      });

      elements.draftList.appendChild(btn);
    });

    const queueCount = (state.queue.queued ? state.queue.queued.length : 0) + (state.queue.active ? 1 : 0);
    const queueSuffix = queueCount > 0 ? `, ${queueCount} submitting` : "";
    elements.sidebarSummary.textContent = `${approvedCount} approved, ${sentCount} sent, ${reviseCount} AI edits${queueSuffix}`;
    if (hasEmailRecipients()) {
      elements.btnSendApproved.textContent = `Send Approved (${approvedCount})`;
      elements.btnSendApproved.disabled = approvedCount === 0 || state.busy;
    }
    elements.btnAiReviseClose.hidden = reviseCount === 0;
  }

  function renderEditor() {
    const draft = state.drafts[state.selectedIndex];
    if (!draft) {
      elements.draftHeading.textContent = "No email drafts found";
      elements.draftMeta.textContent = "";
      return;
    }
    const isSent = draft.status === "sent";
    const isBusySubmit = isActiveListing(draft.listing_id) || isQueuedListing(draft.listing_id);
    const headingVehicle = draft.vehicle_label || draft.listing_id || "Vehicle Draft";
    elements.draftHeading.textContent = `#${draft.rank || state.selectedIndex + 1} ${headingVehicle}`;
    const dist = draft.distance_miles ? `${Math.round(draft.distance_miles)} mi` : "";
    elements.draftMeta.textContent = [
      draft.dealer_name || "",
      dist,
      `Est. OTD ${formatMoney(draft.asking_otd_usd)}`,
      `Target OTD ${formatMoney(draft.target_otd_usd)}`,
    ]
      .filter(Boolean)
      .join(" | ");

    elements.linkListing.href = draft.listing_url || "#listing";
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
    if (!hasToEmail) {
      elements.btnApprove.textContent = isSent
        ? "Sent"
        : isActiveListing(draft.listing_id)
          ? "Submitting in Background..."
          : isQueuedListing(draft.listing_id)
            ? "Queued in Background..."
            : "Verify & Fill Form";
    } else {
      elements.btnApprove.textContent = isSent ? "Sent" : draft.approved ? "Approved (Next)" : "Approve & Next";
    }
    if (draft.listing_id && state.submitNotes[draft.listing_id] && !isSent) {
      elements.formNote.textContent = state.submitNotes[draft.listing_id];
    }
    elements.btnSkip.disabled = isSent || isActiveListing(draft.listing_id);
    elements.btnSaveDraft.disabled = isSent;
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
    elements.formBadge.dataset.state = (hasMissing || preview.has_captcha) ? "revise" : "approved";
    if (preview.form_url) {
      elements.formUrlLink.href = preview.form_url;
      elements.formUrlLink.hidden = false;
    } else {
      elements.formUrlLink.hidden = true;
    }
    elements.formNote.textContent = preview.note || "";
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

  async function inspectAllFormsInBackground(manualTrigger) {
    if (hasEmailRecipients()) return;
    if (manualTrigger) {
      elements.btnInspectAllForms.disabled = true;
      elements.btnInspectAllForms.textContent = "Inspecting...";
      showStatus(elements.globalStatus, "Checking all dealer contact forms in the background for required fields and character limits...", "info");
    }
    try {
      const data = await apiRequest("/api/form/inspect-all", { method: "POST", body: "{}" });
      const results = data.results || {};
      state.drafts.forEach(function (draft) {
        const lid = draft.listing_id;
        if (results[lid]) {
          state.formPreviews[formCacheKey(draft)] = results[lid];
        }
      });
      const current = state.drafts[state.selectedIndex];
      if (current && !(current.to_email || "").trim()) {
        const key = formCacheKey(current);
        if (state.formPreviews[key]) {
          renderFormPreviewData(state.formPreviews[key]);
        }
      }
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
      approved: draft.approved,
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
  }

  async function saveCurrentIfDirty() {
    if (!state.dirty) return;
    await saveDraftToServer({});
  }

  function advanceToNextPending() {
    const total = state.drafts.length;
    for (let offset = 1; offset <= total; offset += 1) {
      const idx = (state.selectedIndex + offset) % total;
      const itemState = effectiveState(state.drafts[idx]);
      if (itemState === "draft") {
        state.selectedIndex = idx;
        renderSidebar();
        renderEditor();
        return;
      }
    }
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
    if (!active && queued.length === 0) {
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
    elements.queueBarText.textContent = parts.join(" | ");
    elements.btnStopActive.hidden = !active;
  }

  function applyServerQueue(queuePayload, draftsPayload) {
    const incoming = queuePayload || { running: false, active: null, queued: [], results: {} };
    state.queue = {
      running: Boolean(incoming.running),
      active: incoming.active || null,
      queued: Array.isArray(incoming.queued) ? incoming.queued : [],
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
    Object.entries(state.queue.results).forEach(function (pair) {
      const lid = pair[0];
      const res = pair[1] || {};
      const fin = Number(res.finished_at || 0);
      if (fin > Number(state.seenResultTimes[lid] || 0)) {
        state.seenResultTimes[lid] = fin;
        state.submitNotes[lid] = res.message || "";
        const dealerObj = state.drafts.find(function (d) {
          return d.listing_id === lid;
        });
        const label = (dealerObj && dealerObj.dealer_name) || lid;
        const tone = res.submitted ? "success" : res.has_captcha ? "info" : "error";
        showStatus(elements.globalStatus, `${label}: ${res.message}`, tone);
      }
    });
    renderQueueBar();
    renderSidebar();
    renderEditor();
    if (elements.closeDialog.open) {
      renderCloseDialogContent();
    }
    if (state.queue.running) {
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
        applyServerQueue(data.queue, data.drafts);
      } catch (_err) {
        return;
      }
    }, 1000);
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

  async function finishAndClose(action, button, bgChoice) {
    if (!bgChoice && hasPendingQueue()) {
      openCloseDialog(action, button);
      return;
    }
    closeCloseDialog();
    await saveCurrentIfDirty();
    state.closingConfirmed = true;
    pulseConfirm(button);
    try {
      const result = await apiRequest("/api/finish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: action, background: bgChoice || "" }),
      });
      showStatus(
        elements.globalStatus,
        result.message || "Saved. This window can now close while CarFinder continues.",
        "success"
      );
      setTimeout(function () {
        window.close();
      }, 180);
    } catch (err) {
      state.closingConfirmed = false;
      showStatus(elements.globalStatus, err.message, "error");
    }
  }

  function openConfirmModal() {
    const approved = state.drafts.filter(function (draft) {
      return draft.approved && draft.status !== "sent";
    });
    if (approved.length === 0) return;

    const missingEmail = approved.filter(function (draft) {
      return !(draft.to_email || "").trim();
    });
    elements.confirmList.textContent = "";
    approved.forEach(function (draft) {
      const li = document.createElement("li");
      li.textContent = `${draft.dealer_name || draft.listing_id} (${draft.to_email || "Missing recipient email"}) - ${draft.subject || ""}`;
      elements.confirmList.appendChild(li);
    });

    if (!state.account.connected) {
      elements.confirmDesc.textContent = "Connect your dedicated car-shopping email in Email Setup above before sending directly, or use Open in Gmail Web inside More options (no app passcode needed).";
      elements.btnConfirmSend.disabled = true;
    } else if (missingEmail.length > 0) {
      elements.confirmDesc.textContent = "One or more approved drafts still need a dealer email address. Click Open Listing or Dealer Contact Form above to find the link or skip web-form dealers.";
      elements.btnConfirmSend.disabled = true;
    } else {
      const uniqueRecipients = new Set(approved.map(function (d) { return (d.to_email || "").trim().toLowerCase(); }));
      const mergeNote = uniqueRecipients.size < approved.length
        ? ` (${uniqueRecipients.size} consolidated emails to unique dealers)`
        : "";
      elements.confirmDesc.textContent = `Ready to send ${approved.length} approved draft(s)${mergeNote} from ${state.account.email}:`;
      elements.btnConfirmSend.disabled = false;
    }

    elements.mainWorkspace.setAttribute("inert", "");
    elements.confirmDialog.showModal();
  }

  function closeConfirmModal() {
    if (elements.confirmDialog.open) {
      elements.confirmDialog.close();
    }
    elements.mainWorkspace.removeAttribute("inert");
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
    elements.btnMappingFillOnly.disabled = Boolean(missingReq.length > 0 || !preview.form_url);
    const needsConsentAck = reqBoxes.length > 0 && !elements.inputMappingConsent.checked;
    const submitBlocked = Boolean(missingReq.length > 0 || !preview.form_url || preview.has_captcha || needsConsentAck);
    elements.btnMappingFillSubmit.disabled = submitBlocked;
    if (preview.has_captcha) {
      elements.btnMappingFillSubmit.title = "Dealer uses human verification: choose Fill Only (Review in Browser) and submit after solving.";
    } else if (missingReq.length > 0) {
      elements.btnMappingFillSubmit.title = `Add required ${missingReq.join(", ")} above first.`;
    } else if (needsConsentAck) {
      elements.btnMappingFillSubmit.title = "Tick the required dealer consent box above before Fill & Submit.";
    } else {
      elements.btnMappingFillSubmit.title = "Run Chrome silently in the background, fill all mapped fields, submit, and confirm acceptance.";
    }
  }

  async function openMappingModal() {
    await saveCurrentIfDirty();
    const draft = state.drafts[state.selectedIndex];
    if (!draft) return;
    elements.mappingTitle.textContent = `Checking Form: ${draft.dealer_name || draft.listing_id}`;
    elements.mappingDesc.textContent = "Inspecting detected form boxes and character limits...";
    elements.mappingPhoneBox.hidden = true;
    elements.mappingConsentBox.hidden = true;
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

  function bindEvents() {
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
        if (input === elements.fieldTo) {
          const hasTo = Boolean(elements.fieldTo.value.trim());
          elements.missingEmailHint.hidden = hasTo;
          elements.formPreviewCard.hidden = hasTo;
          renderAccount();
        }
      });
    });

    elements.btnToggleContact.addEventListener("click", function () {
      toggleContactDrawer();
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
        if (targetDraft.listing_id) {
          state.submitNotes[targetDraft.listing_id] = res.message || "";
        }
        renderSidebar();
        renderEditor();
        pulseConfirm(elements.btnApprove);
        showStatus(elements.globalStatus, res.message, res.has_captcha ? "info" : "success");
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

    elements.btnMappingSkip.addEventListener("click", function () {
      skipCurrentDraft(true);
    });

    elements.btnMappingCancel.addEventListener("click", closeMappingModal);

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
      const missingReq = Array.isArray(preview.missing_required_fields) ? preview.missing_required_fields : [];
      const reqBoxes = Array.isArray(preview.required_checkboxes) ? preview.required_checkboxes : [];
      const needsConsentAck = reqBoxes.length > 0 && !elements.inputMappingConsent.checked;
      elements.btnMappingFillSubmit.disabled = Boolean(missingReq.length > 0 || !preview.form_url || preview.has_captcha || needsConsentAck);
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

    elements.btnCheckReplies.addEventListener("click", async function () {
      elements.btnCheckReplies.disabled = true;
      elements.btnCheckReplies.textContent = "Checking Inbox...";
      try {
        const res = await apiRequest("/api/replies/check", { method: "POST", body: "{}" }, 30000);
        if (Array.isArray(res.drafts)) state.drafts = res.drafts;
        state.negotiation = res.negotiation || state.negotiation;
        renderAccount();
        renderSidebar();
        renderEditor();
        pulseConfirm(elements.btnCheckReplies);
        showStatus(elements.globalStatus, res.message, res.quotes_logged > 0 ? "success" : "info");
      } catch (err) {
        showStatus(elements.globalStatus, err.message, "error");
      } finally {
        elements.btnCheckReplies.disabled = false;
        elements.btnCheckReplies.textContent = "Check Replies";
      }
    });

    elements.btnComposeFollowup.addEventListener("click", async function () {
      const targetIndex = state.selectedIndex;
      elements.btnComposeFollowup.disabled = true;
      try {
        const res = await apiRequest("/api/draft/compose-followup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ index: targetIndex }),
        });
        state.drafts[targetIndex] = res.draft;
        if (res.negotiation) state.negotiation = res.negotiation;
        state.dirty = false;
        renderAccount();
        renderSidebar();
        renderEditor();
        pulseConfirm(elements.btnComposeFollowup);
        const advice = state.negotiation && state.negotiation.wait_recommended
          ? "Draft loaded below. Tip: wait for other dealers' written quotes before sending final counters."
          : "Counter / follow-up draft loaded below. Review and approve before sending.";
        showStatus(elements.globalStatus, advice, "info");
      } catch (err) {
        showStatus(elements.globalStatus, err.message, "error");
      } finally {
        elements.btnComposeFollowup.disabled = false;
      }
    });

    elements.btnToggleSetup.addEventListener("click", function () {
      toggleSetupDrawer();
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
      const current = state.drafts[state.selectedIndex];
      const isFormOnly = current && !(elements.fieldTo.value || "").trim();
      if (isFormOnly) {
        await openMappingModal();
      } else {
        await saveDraftToServer({ approved: true, status: "draft" });
        pulseConfirm(elements.btnApprove);
        advanceToNextPending();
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
      await saveCurrentIfDirty();
      if (!hasEmailRecipients()) {
        elements.btnSendApproved.disabled = true;
        showStatus(elements.globalStatus, "Opening and filling approved contact forms in Chrome...", "info");
        try {
          const res = await apiRequest("/api/form/fill-approved", { method: "POST", body: "{}" });
          pulseConfirm(elements.btnSendApproved);
          showStatus(elements.globalStatus, res.message, "success");
        } catch (err) {
          showStatus(elements.globalStatus, err.message, "error");
        } finally {
          renderSidebar();
        }
        return;
      }
      openConfirmModal();
    });

    elements.btnConfirmCancel.addEventListener("click", closeConfirmModal);

    elements.btnConfirmSend.addEventListener("click", async function () {
      elements.btnConfirmSend.disabled = true;
      elements.btnConfirmSend.textContent = "Sending...";
      try {
        const res = await apiRequest("/api/send-approved", { method: "POST" });
        state.drafts = res.drafts;
        closeConfirmModal();
        renderSidebar();
        renderEditor();
        showStatus(elements.globalStatus, res.message, "success");
      } catch (err) {
        closeConfirmModal();
        showStatus(elements.globalStatus, err.message, "error");
      } finally {
        elements.btnConfirmSend.disabled = false;
        elements.btnConfirmSend.textContent = "Send Now";
      }
    });

    elements.btnGmailWeb.addEventListener("click", async function () {
      await saveCurrentIfDirty();
      const draft = state.drafts[state.selectedIndex];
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
      showStatus(elements.globalStatus, "Marked current draft as sent.", "success");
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
      if (hasPendingQueue() && !state.closingConfirmed) {
        event.preventDefault();
        event.returnValue = "";
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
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

    elements.confirmDialog.addEventListener("close", function () {
      elements.mainWorkspace.removeAttribute("inert");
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
          const firstPendingInit = state.drafts.findIndex(function (d) {
            return d.status !== "sent" && d.status !== "skipped";
          });
          if (firstPendingInit >= 0) {
            state.selectedIndex = firstPendingInit;
          }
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
      state.drafts = data.drafts;
      state.negotiation = data.negotiation || state.negotiation;
      renderContactFields();
      renderAccount();
      applyServerQueue(data.queue, data.drafts);
      if (!hasEmailRecipients()) {
        inspectAllFormsInBackground(false);
      }
    } catch (err) {
      showStatus(elements.globalStatus, err.message, "error");
    }
    if (window.EventSource) {
      const eventSource = new EventSource("/api/events");
      eventSource.addEventListener("close", function () {
        eventSource.close();
        window.close();
      });
    } else {
      setInterval(async function () {
        try {
          const res = await fetch("/api/ping");
          if (!res.ok) return;
          const body = await res.json();
          if (body.closing) {
            window.close();
          }
        } catch (_err) {
          return;
        }
      }, 2000);
    }
  }

  init();
})();
