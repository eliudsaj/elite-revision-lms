document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".flash-close").forEach((button) => {
    button.addEventListener("click", () => {
      button.closest(".flash")?.remove();
    });
  });

  document.querySelectorAll("[data-payment-status-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = form.querySelector(".checkout-status-message");
      const button = form.querySelector('button[type="submit"], button:not([type])');
      button.disabled = true;
      message.textContent = "Waiting for M-Pesa PIN confirmation...";
      try {
        const response = await fetch(form.action, {
          method: "POST",
          headers: { "X-Requested-With": "XMLHttpRequest" },
          body: new FormData(form),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Payment failed.");
        if (data.redirect_url) {
          window.location.assign(data.redirect_url);
          return;
        }
        const started = Date.now();
        const poll = async () => {
          const statusResponse = await fetch(`/api/payments/status/${data.api_ref}`);
          const status = await statusResponse.json();
          if (status.status === "approved") {
            message.textContent = "Payment approved. Refreshing...";
            window.location.reload();
            return;
          }
          if (status.status === "failed") {
            message.textContent = status.failed_reason || "Payment failed.";
            button.disabled = false;
            return;
          }
          if (Date.now() - started >= 60000) {
            message.textContent = "Payment is still pending. Check /admin/payments or try again.";
            button.disabled = false;
            return;
          }
          window.setTimeout(poll, 3000);
        };
        poll();
      } catch (error) {
        message.textContent = error.message;
        button.disabled = false;
      }
    });
  });

  document.querySelectorAll("[data-school-open]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector(`#${button.dataset.schoolOpen}`)?.showModal();
    });
  });

  document.querySelectorAll("[data-school-class-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector("#class-action").value = "edit_class";
      document.querySelector("#class-id").value = button.dataset.id;
      document.querySelector("#class-name").value = button.dataset.name;
      document.querySelector("#class-grade").value = button.dataset.grade;
      document.querySelector("#class-curriculum").value = button.dataset.curriculum;
      if (document.querySelector("#class-teacher")) {
        document.querySelector("#class-teacher").value = button.dataset.teacher;
      }
      document.querySelector("#class-dialog-title").textContent = "Edit class";
      document.querySelector("#class-dialog").showModal();
    });
  });

  document.querySelectorAll("[data-school-teacher-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector("#teacher-action").value = "edit_teacher";
      document.querySelector("#teacher-id").value = button.dataset.id;
      document.querySelector("#teacher-name").value = button.dataset.name;
      document.querySelector("#teacher-specialization").value =
        button.dataset.specialization;
      document.querySelector("#teacher-email").closest("label").hidden = true;
      document.querySelector("#teacher-dialog-title").textContent =
        "Edit teacher";
      document.querySelector("#teacher-dialog").showModal();
    });

    document.querySelectorAll("[data-school-learner-edit]").forEach((button) => {
      button.addEventListener("click", () => {
        document.querySelector("#learner-edit-id").value = button.dataset.id;
        document.querySelector("#learner-edit-name").value = button.dataset.name;
        document.querySelector("#learner-edit-curriculum").value =
          button.dataset.curriculum;
        document.querySelector("#learner-edit-grade").value = button.dataset.grade;
        document.querySelector("#learner-edit-exam").checked =
          button.dataset.exam === "true";
        document.querySelector("#learner-edit-dialog").showModal();
      });
    });

    document.querySelectorAll("[data-school-progress]").forEach((button) => {
      button.addEventListener("click", () => {
        document.querySelector("#progress-title").textContent =
          `${button.dataset.name} — recent attempts`;
        const container = document.querySelector("#progress-attempts");
        container.replaceChildren();
        const attempts = button.dataset.attempts.split("|").filter(Boolean);
        if (!attempts.length) {
          const empty = document.createElement("p");
          empty.textContent = "No recent quiz or exam attempts.";
          container.append(empty);
        } else {
          attempts.forEach((item) => {
            const paragraph = document.createElement("p");
            paragraph.textContent = item;
            container.append(paragraph);
          });
        }
        document.querySelector("#progress-dialog").showModal();
      });
    });
  });

  document.querySelectorAll("[data-school-assignment-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector("#assignment-id").value = button.dataset.id;
      document.querySelector("#assignment-title").value = button.dataset.title;
      document.querySelector("#assignment-instructions").value =
        button.dataset.instructions;
      document.querySelector("#assignment-due").value = button.dataset.due;
      document.querySelector("#assignment-dialog").showModal();
    });
  });

  document.querySelectorAll("[data-school-confirm]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.querySelector("#school-confirm-dialog");
      document.querySelector("#school-confirm-message").textContent =
        button.dataset.message;
      document.querySelector("#school-confirm-form").action =
        button.dataset.action;
      document.querySelector("#confirm-action").value =
        button.dataset.classId ? "delete_class" :
        button.dataset.learnerId ? "remove_learner" :
        button.dataset.teacherId ? "deactivate_teacher" :
        "delete_assignment";
      document.querySelector("#confirm-class-id").value =
        button.dataset.classId || "";
      document.querySelector("#confirm-learner-id").value =
        button.dataset.learnerId || "";
      document.querySelector("#confirm-teacher-id").value =
        button.dataset.teacherId || "";
      document.querySelector("#confirm-assignment-id").value =
        button.dataset.assignmentId || "";
      dialog.showModal();
    });
  });

  const learnerSearch = document.querySelector("#learner-search");
  const filterRows = () => {
    const query = learnerSearch?.value.toLowerCase() || "";
    const curriculum = document.querySelector("#curriculum-filter")?.value || "";
    const grade = document.querySelector("#grade-filter")?.value || "";
    const className = document.querySelector("#class-filter")?.value || "";
    document.querySelectorAll(".school-table tbody tr[data-name]").forEach((row) => {
      const text = `${row.dataset.name} ${row.dataset.code}`.toLowerCase();
      row.hidden = !text.includes(query)
        || (curriculum && !row.dataset.curriculum.includes(curriculum))
        || (grade && row.dataset.grade !== grade)
        || (className && row.dataset.class !== className);
    });
  };
  ["learner-search", "curriculum-filter", "grade-filter", "class-filter"].forEach(
    (id) => document.querySelector(`#${id}`)?.addEventListener("input", filterRows)
  );
  document.querySelector("#select-all-learners")?.addEventListener("change", (event) => {
    document.querySelectorAll('.school-table input[name="learner_ids"]').forEach(
      (input) => input.checked = event.target.checked
    );
  });

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
  if (csrfToken) {
    document.querySelectorAll('form[method="post"]').forEach((form) => {
      if (!form.querySelector('input[name="_csrf_token"]')) {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = "_csrf_token";
        input.value = csrfToken;
        form.append(input);
      }
    });
  }

  const confirmDialog = document.querySelector("#admin-confirm-dialog");
  if (confirmDialog) {
    const confirmForm = confirmDialog.querySelector("#admin-confirm-form");
    const confirmMessage = confirmDialog.querySelector("#admin-confirm-message");
    document.querySelectorAll("[data-admin-confirm]").forEach((button) => {
      button.addEventListener("click", () => {
        confirmForm.action = button.dataset.confirmAction;
        confirmMessage.textContent = button.dataset.confirmMessage || "Confirm this action?";
        confirmDialog.showModal();
      });
    });
    confirmDialog.querySelector("[data-admin-modal-close]")?.addEventListener(
      "click",
      () => confirmDialog.close()
    );
  }

  const createUserDialog = document.querySelector("#admin-create-user-dialog");
  document.querySelector("[data-admin-open-user-create]")?.addEventListener(
    "click",
    () => createUserDialog?.showModal()
  );
  const editUserDialog = document.querySelector("#admin-edit-user-dialog");
  document.querySelectorAll("[data-admin-open-user-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector("#edit-user-id").value = button.dataset.userId;
      document.querySelector("#edit-user-name").value = button.dataset.name;
      document.querySelector("#edit-user-email").value = button.dataset.email;
      document.querySelector("#edit-user-role").value = button.dataset.role;
      document.querySelector("#edit-user-curriculum").value =
        button.dataset.curriculum;
      document.querySelector("#edit-user-grade").value = button.dataset.grade;
      document.querySelector("#edit-user-exam").checked =
        button.dataset.exam === "true";
      document.querySelector("#edit-user-active").checked =
        button.dataset.active === "true";
      editUserDialog?.showModal();
    });
  });

  const editCourseDialog = document.querySelector("#admin-edit-course-dialog");
  document.querySelectorAll("[data-admin-open-course-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      const form = document.querySelector("#admin-edit-course-form");
      form.action = `/admin/courses/${button.dataset.courseId}/edit`;
      document.querySelector("#edit-course-title-field").value =
        button.dataset.title;
      document.querySelector("#edit-course-slug").value = button.dataset.slug;
      document.querySelector("#edit-course-curriculum").value =
        button.dataset.curriculum;
      document.querySelector("#edit-course-level").value = button.dataset.level;
      document.querySelector("#edit-course-band").value = button.dataset.band;
      document.querySelector("#edit-course-subject").value =
        button.dataset.subject;
      document.querySelector("#edit-course-summary").value =
        button.dataset.summary;
      document.querySelector("#edit-course-usd").value = button.dataset.usd;
      document.querySelector("#edit-course-kes").value = button.dataset.kes;
      document.querySelector("#edit-course-exam").checked =
        button.dataset.exam === "true";
      document.querySelector("#edit-course-published").checked =
        button.dataset.published === "true";
      editCourseDialog?.showModal();
    });
  });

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
