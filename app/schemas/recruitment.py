from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import BaseOut, CamelModel, Ref, partial

ActiveStatus = Literal["Active", "Inactive"]
JobStatus = Literal["Open", "Closed", "On Hold"]
CandidateStatus = Literal[
    "Applied",
    "Screening",
    "Technical Round",
    "Manager Round",
    "HR Round",
    "Offer Released",
    "Joined",
    "Rejected",
]
CANDIDATE_STATUSES = list(CandidateStatus.__args__)
DocType = Literal["Resume", "Offer Letter", "ID Proof", "Certificate", "Experience Letter", "Other"]
InterviewRound = Literal["Screening", "Technical Round", "Manager Round", "HR Round"]
InterviewMode = Literal["Online", "Office", "Phone"]
InterviewStatus = Literal["Scheduled", "Completed", "Cancelled", "Rescheduled"]
Recommendation = Literal["Hire", "Proceed", "Hold", "Reject"]
OfferStatus = Literal["Draft", "Released", "Accepted", "Rejected", "Expired"]
OFFER_STATUSES = list(OfferStatus.__args__)


# ---- skills -----------------------------------------------------------------
class SkillIn(CamelModel):
    name: str = Field(min_length=1)
    category: str = ""
    description: str = ""
    aliases: list[str] = []
    status: ActiveStatus = "Active"


SkillPatch = partial(SkillIn, "SkillPatch")


class SkillOut(BaseOut):
    name: str
    category: str
    description: str
    aliases: list[str]
    status: ActiveStatus
    candidate_count: int
    job_count: int


# ---- clients ----------------------------------------------------------------
class ClientIn(CamelModel):
    name: str = Field(min_length=1)
    logo_url: str | None = None
    industry: str = ""
    website: str = ""
    description: str = ""
    locations: list[str] = []
    emails: list[str] = []
    phone_numbers: list[str] = []
    contact_person: str = ""
    status: ActiveStatus = "Active"


ClientPatch = partial(ClientIn, "ClientPatch")


class ClientOut(BaseOut):
    name: str
    logo_url: str | None
    industry: str
    website: str
    description: str
    locations: list[str]
    emails: list[str]
    phone_numbers: list[str]
    contact_person: str
    status: ActiveStatus
    job_count: int
    candidate_count: int


class StatusCount(CamelModel):
    status: str
    count: int


class ClientStats(CamelModel):
    job_count: int
    open_job_count: int
    candidate_count: int
    joined_count: int
    pipeline: list[StatusCount]


# ---- jobs -------------------------------------------------------------------
class JobIn(CamelModel):
    title: str = Field(min_length=1)
    description: str = ""
    client_id: str
    department_id: str
    employment_type: str = ""
    experience: str = ""
    location: str = ""
    work_mode: str = ""
    budget_max: float | None = Field(None, ge=0)  # max annual salary; used by talent matching
    max_notice_days: int | None = Field(None, ge=0)
    vacancies: int = Field(1, ge=0)
    status: JobStatus = "Open"
    skill_ids: list[str] = []
    responsibilities: list[str] = []
    requirements: list[str] = []
    benefits: list[str] = []
    posted_date: date | None = None  # defaults to today
    closing_date: date | None = None


JobPatch = partial(JobIn, "JobPatch")


class JobOut(BaseOut):
    title: str
    description: str
    client_id: str
    client: Ref
    department_id: str
    department: Ref
    employment_type: str
    experience: str
    location: str
    work_mode: str
    budget_max: float | None
    max_notice_days: int | None
    vacancies: int
    status: JobStatus
    skill_ids: list[str]
    skills: list[Ref]
    responsibilities: list[str]
    requirements: list[str]
    benefits: list[str]
    posted_date: date
    closing_date: date | None
    applicant_count: int


class TalentMatch(CamelModel):
    id: str
    job_id: str
    subject_id: str
    type: Literal["Employee", "External Candidate"]
    name: str
    current_company: str
    notice_period: int
    current_salary: float
    expected_salary: float
    experience: float
    matched_skill_ids: list[str]
    matched_skills: list[Ref]
    match_percentage: int  # overall weighted score
    skill_match_percentage: int
    score_breakdown: dict[str, int]  # per-criterion 0-100, only criteria the job specifies
    profile_url: str


# ---- candidates -------------------------------------------------------------
class CandidateIn(CamelModel):
    first_name: str = Field(min_length=1)
    last_name: str = ""
    email: str
    phone: str = ""
    current_company: str = ""
    designation: str = ""
    experience: float = Field(0, ge=0)
    notice_period: int = Field(0, ge=0)
    current_ctc: float = Field(0, ge=0, alias="currentCTC")
    expected_ctc: float = Field(0, ge=0, alias="expectedCTC")
    location: str = ""
    job_id: str
    skill_ids: list[str] = []
    status: CandidateStatus = "Applied"
    source: str = ""
    recruiter_id: str
    reference_id: str | None = None


CandidatePatch = partial(CandidateIn, "CandidatePatch")


class CandidateStatusIn(CamelModel):
    status: CandidateStatus


class CandidateOut(BaseOut):
    first_name: str
    last_name: str
    email: str
    phone: str
    current_company: str
    designation: str
    experience: float
    notice_period: int
    current_ctc: float = Field(alias="currentCTC")
    expected_ctc: float = Field(alias="expectedCTC")
    location: str
    job_id: str
    job: Ref
    skill_ids: list[str]
    skills: list[Ref]
    status: CandidateStatus
    source: str
    resume_doc_id: str | None
    resume_url: str | None
    recruiter_id: str
    recruiter: Ref
    reference_id: str | None
    reference: Ref | None


class CandidateDocumentOut(BaseOut):
    candidate_id: str
    name: str
    type: DocType
    size_bytes: int
    url: str
    uploaded_by_id: str
    uploaded_by: Ref


class NoteIn(CamelModel):
    message: str = Field(min_length=1)


class NoteOut(BaseOut):
    candidate_id: str
    author_id: str
    author: Ref
    message: str


# ---- interviews -------------------------------------------------------------
class InterviewIn(CamelModel):
    candidate_id: str
    job_id: str
    round: InterviewRound
    interviewer_id: str
    scheduled_at: datetime
    duration: int = Field(60, ge=1)
    mode: InterviewMode
    meeting_link: str | None = None


class InterviewPatch(CamelModel):
    round: InterviewRound | None = None
    interviewer_id: str | None = None
    scheduled_at: datetime | None = None
    duration: int | None = Field(None, ge=1)
    mode: InterviewMode | None = None
    meeting_link: str | None = None
    status: InterviewStatus | None = None
    feedback: str | None = None
    rating: int | None = Field(None, ge=1, le=5)
    recommendation: Recommendation | None = None


class InterviewOut(BaseOut):
    candidate_id: str
    candidate: Ref
    job_id: str
    job: Ref
    round: InterviewRound
    interviewer_id: str
    interviewer: Ref
    scheduled_at: datetime
    duration: int
    mode: InterviewMode
    meeting_link: str | None
    status: InterviewStatus
    feedback: str | None
    rating: int | None
    recommendation: Recommendation | None


# ---- offers -----------------------------------------------------------------
class OfferIn(CamelModel):
    candidate_id: str
    job_id: str
    approved_by_id: str
    offered_ctc: float = Field(gt=0, alias="offeredCTC")
    currency: str = "INR"
    joining_date: date
    offer_date: date
    expiry_date: date
    remarks: str | None = None


class OfferPatch(CamelModel):
    status: Literal["Accepted", "Rejected", "Expired"] | None = None
    approved_by_id: str | None = None
    offered_ctc: float | None = Field(None, gt=0, alias="offeredCTC")
    currency: str | None = None
    joining_date: date | None = None
    offer_date: date | None = None
    expiry_date: date | None = None
    remarks: str | None = None


class OfferOut(BaseOut):
    candidate_id: str
    candidate: Ref
    job_id: str
    job: Ref
    offered_ctc: float = Field(alias="offeredCTC")
    currency: str
    joining_date: date
    offer_date: date
    expiry_date: date
    status: OfferStatus
    approved_by_id: str
    approved_by: Ref
    remarks: str | None


class OfferStats(CamelModel):
    total: int
    by_status: list[StatusCount]
    acceptance_rate: float | None
