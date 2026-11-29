document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".visual-image").forEach((image) => {
    const showFallback = () => {
      image.hidden = true;
      image.closest("[data-image-fallback]")?.classList.add("image-fallback");
    };
    image.addEventListener("error", showFallback, { once: true });
    if (image.complete && !image.naturalWidth) showFallback();
  });

  const accountRole = document.querySelector("#account-role");
  if (accountRole) {
    const tutorFields = document.querySelector(".tutor-fields");
    const adminFields = document.querySelector(".admin-fields");
    const updateRoleFields = () => {
      tutorFields.hidden = accountRole.value !== "tutor";
      adminFields.hidden = accountRole.value !== "admin";
    };
    accountRole.addEventListener("change", updateRoleFields);
    updateRoleFields();
  }

  const checkoutForm = document.querySelector(".checkout-form-panel");
  if (checkoutForm) {
    const mpesaCode = checkoutForm.querySelector(".mpesa-code-field");
    const currencyField = checkoutForm.querySelector(".online-currency");
    const codeInput = mpesaCode.querySelector("input");
    const updatePaymentFields = () => {
      const method = checkoutForm.querySelector('input[name="payment_method"]:checked')?.value;
      const mpesa = method === "mpesa";
      mpesaCode.hidden = !mpesa;
      currencyField.hidden = mpesa;
      codeInput.required = mpesa;
    };
    checkoutForm.querySelectorAll('input[name="payment_method"]').forEach((input) => {
      input.addEventListener("change", updatePaymentFields);
    });
    updatePaymentFields();
  }

  const studioType = document.querySelector("#studio-resource-type");
  if (studioType) {
    const typeFields = [...document.querySelectorAll(".studio-type-fields")];
    const requiredByType = {
      study_notes: ["notes_html"],
      video_tutorial: ["video_url"],
      topical_test: ["question_text", "option_a", "option_b", "option_c", "option_d", "correct_option"],
      pdf_notes: [],
      past_paper: [],
    };
    const materialFile = document.querySelector('input[name="material_file"]');
    const updateStudioFields = () => {
      const activeType = studioType.value;
      typeFields.forEach((group) => {
        const active = group.dataset.studioType === activeType;
        group.hidden = !active;
        group.querySelectorAll("input,select,textarea").forEach((input) => {
          input.required = active && requiredByType[activeType]?.includes(input.name);
        });
      });
      if (materialFile) {
        materialFile.required = ["pdf_notes", "past_paper"].includes(activeType);
      }
    };
    studioType.addEventListener("change", updateStudioFields);
    updateStudioFields();
  }

  const linkedLesson = document.querySelector("#studio-linked-lesson");
  if (linkedLesson) {
    const form = linkedLesson.closest("form");
    const curriculumField = form.querySelector('select[name="curriculum"]');
    const levelField = form.querySelector('input[name="level"]');
    const subjectField = form.querySelector('select[name="subject"]');
    const updateLinkedLessonTags = () => {
      const option = linkedLesson.selectedOptions[0];
      if (!option?.value) return;
      curriculumField.value = option.dataset.curriculum;
      levelField.value = option.dataset.level;
      subjectField.value = option.dataset.subject;
    };
    linkedLesson.addEventListener("change", updateLinkedLessonTags);
    updateLinkedLessonTags();
  }

  const schoolPaymentMethod = document.querySelector("#school-payment-method");
  if (schoolPaymentMethod) {
    const mpesaField = document.querySelector(".school-mpesa-code");
    const mpesaCode = mpesaField.querySelector("input");
    const updateSchoolPaymentFields = () => {
      const mpesa = schoolPaymentMethod.value === "M-Pesa";
      mpesaField.hidden = !mpesa;
      mpesaCode.required = mpesa;
    };
    schoolPaymentMethod.addEventListener("change", updateSchoolPaymentFields);
    updateSchoolPaymentFields();
  }

  const menuButton = document.querySelector(".menu-toggle");
  const nav = document.querySelector(".main-nav");
  if (menuButton && nav) {
    menuButton.addEventListener("click", () => {
      const open = nav.classList.toggle("open");
      menuButton.setAttribute("aria-expanded", String(open));
    });
  }

  const childReportSelect = document.querySelector("#child-report-select");
  if (childReportSelect) {
    const childReports = [...document.querySelectorAll("[data-child-report]")];
    const showChildReport = () => {
      childReports.forEach((report) => {
        report.hidden = report.id !== childReportSelect.value;
      });
    };
    childReportSelect.addEventListener("change", showChildReport);
    showChildReport();
  }

  const bookingDialog = document.querySelector("#booking-dialog");
  if (bookingDialog) {
    const form = bookingDialog.querySelector(".booking-form");
    const dateInput = form.querySelector('input[name="scheduled_local"]');
    const now = new Date();
    dateInput.min = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
    document.querySelectorAll(".book-tutor").forEach((button) => {
      button.addEventListener("click", () => {
        form.querySelector("#booking-tutor-id").value = button.dataset.tutor;
        form.querySelector("#booking-tutor-name").textContent = button.dataset.name;
        form.querySelector("#booking-tutor-subjects").textContent = button.dataset.subjects;
        form.querySelector("#booking-tutor-initial").textContent = button.dataset.name
          .trim()
          .charAt(0);
        bookingDialog.showModal();
      });
    });
  }

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((item) => item.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((panel) => panel.classList.remove("active"));
      tab.classList.add("active");
      document.querySelector(`#panel-${tab.dataset.tab}`)?.classList.add("active");
    });
  });

  document.querySelectorAll(".practice-option").forEach((option) => {
    option.addEventListener("click", () => {
      const options = [...option.parentElement.querySelectorAll(".practice-option")];
      options.forEach((item) => item.classList.remove("correct", "incorrect"));
      const correct = option.dataset.answer === option.dataset.correct;
      options.forEach((item) => {
        item.setAttribute("aria-pressed", String(item === option));
        if (item.dataset.answer === option.dataset.correct) {
          item.classList.add("correct");
        }
      });
      if (!correct) option.classList.add("incorrect");
      const feedback = option.parentElement.nextElementSibling;
      const answerNote = correct
        ? "Correct. "
        : `Not quite. The correct answer is ${option.dataset.correct}. ${option.dataset.correctAnswer}. `;
      feedback.textContent = `${answerNote}${option.dataset.explanation}`;
      feedback.classList.toggle("feedback-correct", correct);
      feedback.classList.toggle("feedback-incorrect", !correct);
    });
  });

  const form = document.querySelector("#exam-form");
  const questions = [...document.querySelectorAll(".exam-question")];
  if (form && questions.length) {
    let active = 0;
    const showQuestion = (index) => {
      active = Math.max(0, Math.min(index, questions.length - 1));
      questions.forEach((question, i) => question.classList.toggle("visible", i === active));
      document.querySelectorAll(".question-nav").forEach((button, i) => {
        button.classList.toggle("current", i === active);
        button.setAttribute("aria-current", i === active ? "step" : "false");
      });
    };
    document.querySelectorAll(".question-nav").forEach((button) => {
      button.addEventListener("click", () => showQuestion(Number(button.dataset.question) - 1));
    });
    questions.forEach((question, index) => {
      question.querySelector(".prev-question")?.addEventListener("click", () => showQuestion(index - 1));
      question.querySelector(".next-question")?.addEventListener("click", () => showQuestion(index + 1));
      question.querySelectorAll("input[type=radio]").forEach((input) => {
        input.addEventListener("change", () => {
          document.querySelector(`.question-nav[data-question="${index + 1}"]`)?.classList.add("answered");
        });
      });
    });

    const timer = document.querySelector("#exam-timer");
    if (timer) {
      let remaining = Number(timer.dataset.seconds);
      const render = () => {
        const minutes = Math.floor(remaining / 60);
        const seconds = remaining % 60;
        timer.textContent = `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
        if (remaining <= 300) timer.closest(".timer-card").classList.add("urgent");
        if (remaining <= 0) form.requestSubmit();
        remaining -= 1;
      };
      render();
      window.setInterval(render, 1000);
    }
    form.addEventListener("submit", (event) => {
      if (!window.confirm("Submit your exam now? You can’t change your answers afterwards.")) {
        event.preventDefault();
      }
    });
  }
});
