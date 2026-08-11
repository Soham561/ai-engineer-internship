from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, HttpUrl


class Source(BaseModel):
    name: str
    url: HttpUrl


class ResearchPaperContent(BaseModel):
    title: str
    authors: List[str]
    paper_url: HttpUrl
    github_url: Optional[HttpUrl] = None
    github_stars: Optional[int] = None
    published_date: datetime


class ResearchPaper(BaseModel):
    schemaVersion: str = "1.0"
    recordType: str = "RESEARCH_PAPER"
    source: Source
    content: ResearchPaperContent
    collectedAt: datetime


class StartupContent(BaseModel):
    entityName: str
    employeeCount: Optional[int] = None
    description: Optional[str] = None
    website: Optional[HttpUrl] = None
    location: Optional[str] = None
    foundedYear: Optional[int] = None
    industry: Optional[str] = None


class StartupRecord(BaseModel):
    schemaVersion: str = "1.0"
    recordType: str = "STARTUP"
    source: Source
    content: StartupContent
    collectedAt: datetime


class ProductContent(BaseModel):
    startupName: str
    productDescription: Optional[str] = None
    pricingModel: Optional[str] = None


class ProductRecord(BaseModel):
    schemaVersion: str = "1.0"
    recordType: str = "PRODUCT"
    source: Source
    content: ProductContent
    collectedAt: datetime


class NewsContent(BaseModel):
    headline: str
    summary: Optional[str] = None
    articleUrl: HttpUrl
    publishedAt: datetime
    fullText: Optional[str] = None


class NewsRecord(BaseModel):
    schemaVersion: str = "1.0"
    recordType: str = "NEWS"
    source: Source
    content: NewsContent
    collectedAt: datetime


class JobContent(BaseModel):
    jobTitle: str
    company: str
    location: str
    jobUrl: HttpUrl
    postedAt: datetime


class JobRecord(BaseModel):
    schemaVersion: str = "1.0"
    recordType: str = "JOB"
    source: Source
    content: JobContent
    collectedAt: datetime


class LLMExtractionResult(BaseModel):
    success: bool
    provider: Optional[str] = None
    recordType: str
    sourceUrl: HttpUrl
    content: Optional[dict] = None
    error: Optional[str] = None