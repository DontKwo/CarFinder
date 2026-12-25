(function () {
  "use strict";

  const state = {
    account: { connected: false, email: "", provider: "" },
    contact: { first_name: "", last_name: "", email: "", phone: "", home_zip: "" },
    drafts: [],
    formPreviews: {},
    submitQueue: [],
    queuedListingIds: {},
    activeSubmitListingId: "",
    queueRunning: false,
    submitNotes: {},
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

    const btnToggleContact = makeButton("btn-toggle-contact", "Contact Info", "Edit your name, email, and phone used for forms", "ui-btn-subtle", "frequent");
    const btnToggleSetup = makeButton("btn-toggle-setup", "Email Setup", "Open or hide email account setup", "ui-btn-subtle", "frequent");
    const btnTheme = makeButton("btn-theme", "Theme", "Switch light or dark theme", "", "frequent");
    const btnCloseTop = makeButton("btn-close-top", "Done & Close", "Close review window and return to assistant", "", "frequent");

    const topbar = createNode("header", { class: "topbar" }, [
      createNode("div", { class: "topbar-title-group" }, [
        createNode("h1", { text: "Quote Email Review" }),
        accountPill,
      ]),
      createNode("div", { class: "topbar-actions" }, [btnToggleContact, btnToggleSetup, btnTheme, btnCloseTop]),
    ]);

    const btnHideContact = makeButton("btn-hide-contact", "Hide Contact Info", "Collapse your contact details panel", "", "frequent");
    const inputFirstName = createNode("input", { id: "input-first-name", type: "text", placeholder: "First name" });
    const inputLastName = createNode("input", { id: "input-last-name", type: "text", placeholder: "Last name" });
    const inputContactEmail = createNode("input", { id: "input-contact-email", type: "email", placeholder: "Reply email for dealer forms" });
    const inputContactPhone = createNode("input", { id: "input-contact-phone", type: "tel", placeholder: "Needed only if dealer requires *Phone" });
    const btnSaveContact = makeButton("btn-save-contact", "Save Contact Info", "Save your name, email, and phone for form fills and message signoffs", "ui-btn-primary", "frequent", "submit");
    const contactStatus = createNode("div", { class: "status-banner", id: "contact-status", role: "status", hidden: true });

    const contactForm = createNode("form", { class: "contact-form", id: "contact-form" }, [
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-first-name", text: "First Name" }), inputFirstName]),
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-last-name", text: "Last Name" }), inputLastName]),
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-contact-email", text: "Your Reply Email (For Forms)" }), inputContactEmail]),
      createNode("div", { class: "field-group" }, [createNode("label", { for: "input-contact-phone", text: "Phone Number (If Form Requires *Phone)" }), inputContactPhone]),
      createNode("div", {}, [btnSaveContact]),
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
      text: "Note: Google hides App Passcodes until 2-Step Verification is turned on for that account (and some managed accounts block it). Turn on Step 1 first, or skip setup and click More options -> Open in Gmail Web below to send directly from your browser.",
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

    const fieldSubject = createNode("input", { id: "field-subject", type: "text" });
    const fieldBody = createNode("textarea", { id: "field-body" });
    const fieldAiNote = createNode("input", {
      id: "field-ai-note",
      type: "text",
      placeholder: "Ask for a lower price target, firmer tone, or cash buyer note",
    });

    const editorPane = createNode("section", { class: "editor-pane ui-rubber-scroll", id: "editor-pane", "aria-live": "polite" }, [
      globalStatus,
      createNode("div", { class: "vehicle-bar" }, [
        createNode("div", {}, [draftHeading, draftMeta]),
        createNode("div", { class: "link-row" }, [linkListing, linkDealerContact]),
      ]),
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
    const btnSkip = makeButton("btn-skip", "Skip", "Skip this dealer for now", "", "frequent");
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
      createNode("div", { class: "modal-actions" }, [btnMappingCancel, btnMappingFillOnly, btnMappingFillSubmit]),
    ]);

    root.appendChild(topbar);
    root.appendChild(contactWrap);
    root.appendChild(setupWrap);
    root.appendChild(mainWorkspace);
    root.appendChild(footerBar);
    root.appendChild(confirmDialog);
    root.appendChild(mappingDialog);

    return {
      appShell: root,
      mainWorkspace: mainWorkspace,
      accountPill: accountPill,
      accountPillText: accountPillText,
      btnInspectAllForms: btnInspectAllForms,
      btnToggleContact: btnToggleContact,
      btnHideContact: btnHideContact,
      contactWrap: contactWrap,
      contactForm: contactForm,
      inputFirstName: inputFirstName,
      inputLastName: inputLastName,
      inputContactEmail: inputContactEmail,
      inputContactPhone: inputContactPhone,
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
      btnMappingCancel: btnMappingCancel,
      btnMappingFillOnly: btnMappingFillOnly,
      btnMappingFillSubmit: btnMappingFillSubmit,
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

  async function apiRequest(url, options) {
    try {
      const response = await fetch(url, options);
      const data = await response.json();
      if (!response.ok || data.error) {
        throw new Error(data.error || "Request failed.");
      }
      return data;
    } catch (err) {
      throw err instanceof Error ? err : new Error("Network communication error.");
    }
  }

  function effectiveState(draft) {
    if (draft.status === "sent") return "sent";
    if (state.activeSubmitListingId && state.activeSubmitListingId === draft.listing_id) return "submitting";
    if (draft.listing_id && state.queuedListingIds[draft.listing_id]) return "queued";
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
  }

  function renderAccount() {
    const emailMode = hasEmailRecipients();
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

    const queueCount = state.submitQueue.length + (state.activeSubmitListingId ? 1 : 0);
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
    const isBusySubmit = Boolean(
      draft.listing_id && (state.activeSubmitListingId === draft.listing_id || state.queuedListingIds[draft.listing_id])
    );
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
    elements.fieldAiNote.value = draft.ai_revision_note || "";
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
        : state.activeSubmitListingId === draft.listing_id
          ? "Submitting in Background..."
          : state.queuedListingIds[draft.listing_id]
            ? "Queued in Background..."
            : "Verify & Fill Form";
    } else {
      elements.btnApprove.textContent = draft.approved ? "Approved (Next)" : "Approve & Next";
    }
    if (draft.listing_id && state.submitNotes[draft.listing_id] && !isSent) {
      elements.formNote.textContent = state.submitNotes[draft.listing_id];
    }
    elements.btnSkip.disabled = isSent;
    elements.btnSaveDraft.disabled = isSent;
    state.dirty = false;
  }

  function formCacheKey(draft) {
    const contactSig = `${state.contact.first_name}|${state.contact.last_name}|${state.contact.email}|${state.contact.phone}|${(draft.body || "").length}`;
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

  async function saveDraftToServer(overrides) {
    const draft = state.drafts[state.selectedIndex];
    if (!draft) return;
    const payload = {
      index: state.selectedIndex,
      to_email: elements.fieldTo.value.trim(),
      subject: elements.fieldSubject.value,
      body: elements.fieldBody.value,
      ai_revision_note: elements.fieldAiNote.value.trim(),
      approved: draft.approved,
      status: draft.status,
      ...overrides,
    };
    const data = await apiRequest("/api/draft/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.drafts[state.selectedIndex] = data.draft;
    state.dirty = false;
    renderSidebar();
    renderEditor();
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

  async function finishAndClose(action, button) {
    if (state.queueRunning || state.submitQueue.length > 0 || state.activeSubmitListingId) {
      const remaining = state.submitQueue.length + (state.activeSubmitListingId ? 1 : 0);
      showStatus(
        elements.globalStatus,
        `Still finishing ${remaining} background submission(s). Wait until they finish before closing.`,
        "info"
      );
      return;
    }
    await saveCurrentIfDirty();
    pulseConfirm(button);
    const result = await apiRequest("/api/finish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: action }),
    });
    showStatus(
      elements.globalStatus,
      result.message || "Saved. This window can now close while CarFinder continues.",
      "success"
    );
    setTimeout(function () {
      window.close();
    }, 180);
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

    [elements.inputFirstName, elements.inputLastName, elements.inputContactEmail, elements.inputContactPhone].forEach(function (inp) {
      inp.addEventListener("input", function () {
        state.contact.first_name = elements.inputFirstName.value.trim();
        state.contact.last_name = elements.inputLastName.value.trim();
        state.contact.email = elements.inputContactEmail.value.trim();
        state.contact.phone = elements.inputContactPhone.value.trim();
        const fullName = `${state.contact.first_name} ${state.contact.last_name}`.trim() || "[Your Name]";
        const signoffBlock = state.contact.phone ? `$1\n${fullName}\n${state.contact.phone}\n` : `$1\n${fullName}\n`;
        const updatedBody = elements.fieldBody.value.replace(/(Best,|Thank you,)\s*\n[^\n]*(?:\n[^\n]+)?\s*$/, signoffBlock);
        if (updatedBody !== elements.fieldBody.value) {
          elements.fieldBody.value = updatedBody;
          if (state.drafts[state.selectedIndex]) {
            state.drafts[state.selectedIndex].body = updatedBody;
          }
          state.dirty = true;
        }
        const currentDraft = state.drafts[state.selectedIndex];
        if (currentDraft && !(currentDraft.to_email || "").trim() && currentDraft.status !== "sent") {
          loadAndRenderFormPreview(state.selectedIndex);
        }
      });
    });

    elements.contactForm.addEventListener("submit", async function (event) {
      event.preventDefault();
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
        showStatus(elements.contactStatus, "Saved your name, email, and phone for form fills and quote signoffs.", "success");
      } catch (err) {
        showStatus(elements.contactStatus, err.message, "error");
      } finally {
        elements.btnSaveContact.disabled = false;
      }
    });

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

    async function drainSubmitQueue() {
      if (state.queueRunning) return;
      state.queueRunning = true;
      try {
        while (state.submitQueue.length > 0) {
          const job = state.submitQueue.shift();
          if (!job) continue;
          delete state.queuedListingIds[job.listingId];
          state.activeSubmitListingId = job.listingId;
          renderSidebar();
          renderEditor();
          showStatus(
            elements.globalStatus,
            `Submitting ${job.dealerName} in background... (${state.submitQueue.length} remaining in queue)`,
            "info"
          );
          try {
            const res = await apiRequest("/api/form/fill", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                index: job.index,
                form_url: job.formUrl,
                submit: true,
                consent_acknowledged: Boolean(job.consentAck),
              }),
            });
            const matchIdx = state.drafts.findIndex(function (d) {
              return d.listing_id === job.listingId;
            });
            const writeIdx = matchIdx >= 0 ? matchIdx : job.index;
            if (res.draft) {
              state.drafts[writeIdx] = res.draft;
            }
            state.submitNotes[job.listingId] = res.message || "";
            const tone = res.submitted ? "success" : res.has_captcha ? "info" : "error";
            showStatus(elements.globalStatus, `${job.dealerName}: ${res.message}`, tone);
          } catch (err) {
            state.submitNotes[job.listingId] = err.message || "Background submit failed.";
            showStatus(elements.globalStatus, `${job.dealerName}: ${err.message}`, "error");
          } finally {
            state.activeSubmitListingId = "";
            renderSidebar();
            renderEditor();
          }
        }
      } finally {
        state.queueRunning = false;
        state.activeSubmitListingId = "";
        renderSidebar();
        renderEditor();
      }
    }

    function enqueueBackgroundSubmit(targetIndex, formHref, consentAcknowledged) {
      const targetDraft = state.drafts[targetIndex];
      if (!targetDraft || !targetDraft.listing_id) return;
      if (state.activeSubmitListingId === targetDraft.listing_id || state.queuedListingIds[targetDraft.listing_id]) {
        return;
      }
      state.queuedListingIds[targetDraft.listing_id] = true;
      state.submitQueue.push({
        index: targetIndex,
        listingId: targetDraft.listing_id,
        dealerName: targetDraft.dealer_name || targetDraft.listing_id,
        formUrl: formHref,
        consentAck: Boolean(consentAcknowledged),
      });
      renderSidebar();
      renderEditor();
      const totalWaiting = state.submitQueue.length + (state.activeSubmitListingId ? 1 : 0);
      showStatus(
        elements.globalStatus,
        `Queued ${targetDraft.dealer_name || "dealer"} for background submission (${totalWaiting} active). You can move to the next dealer now.`,
        "info"
      );
      drainSubmitQueue();
    }

    elements.btnInspectAllForms.addEventListener("click", function () {
      toggleMoreMenu(false);
      inspectAllFormsInBackground(true);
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
      await saveDraftToServer({ approved: true, status: "draft" });
      await fillOnlyDraftInBrowser(targetIndex, formHref, consentAck);
    });

    elements.btnMappingFillSubmit.addEventListener("click", async function () {
      const targetIndex = state.selectedIndex;
      const formHref = elements.formUrlLink.hidden ? "" : elements.formUrlLink.getAttribute("href");
      const consentAck = Boolean(elements.inputMappingConsent.checked);
      closeMappingModal();
      await saveDraftToServer({ approved: true, status: "draft" });
      enqueueBackgroundSubmit(targetIndex, formHref, consentAck);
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
        "Opened 2-Step Verification settings. Enable it there before opening Get App Passcode, or send directly from More options -> Open in Gmail Web."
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

    elements.btnSkip.addEventListener("click", async function () {
      await saveDraftToServer({ approved: false, status: "skipped" });
      pulseConfirm(elements.btnSkip);
      advanceToNextPending();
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
      finishAndClose("request_ai_edits", elements.btnAiReviseClose);
    });

    elements.btnDoneClose.addEventListener("click", function () {
      toggleMoreMenu(false);
      finishAndClose("done", elements.btnDoneClose);
    });

    elements.btnCloseTop.addEventListener("click", function () {
      finishAndClose("done", elements.btnCloseTop);
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        if (elements.mappingDialog.open) {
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
          renderContactFields();
          renderAccount();
          renderSidebar();
          renderEditor();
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
      renderContactFields();
      renderAccount();
      renderSidebar();
      renderEditor();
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
