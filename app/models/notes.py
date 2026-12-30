from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Computed, ForeignKey, ForeignKeyConstraint,
    Index, Integer, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import deferred, relationship

from app.const.notes import NotesFolderType
from app.models.base import BaseModel

__all__ = (
    'NotesFolder',
    'Note',
    'NotesAttachment',
    'NotesImport',
)


class NotesFolder(BaseModel):
    __tablename__ = 'notes_folders'

    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    parent_id = Column(Integer, ForeignKey('notes_folders.id'), nullable=True, index=True)
    folder_type = Column(String(length=256), nullable=False, default=NotesFolderType.REGULAR)
    name = Column(String(length=256), nullable=False)

    # Relationships
    user = relationship('User', back_populates='notes_folders')
    notes = relationship('Note', foreign_keys='Note.folder_id', back_populates='folder')
    parent = relationship(
        'NotesFolder', foreign_keys=[parent_id], remote_side='NotesFolder.id', back_populates='subfolders',
    )
    subfolders = relationship(
        'NotesFolder', foreign_keys=[parent_id], back_populates='parent', cascade='all, delete-orphan',
    )

    __table_args__ = (
        UniqueConstraint('id', 'user_id', name='uq_notes_folders_id_user_id'),
        ForeignKeyConstraint(
            ['parent_id', 'user_id'], ['notes_folders.id', 'notes_folders.user_id'],
            name='fk_notes_folders_parent_owner',
        ),
        CheckConstraint('parent_id <> id', name='ck_notes_folders_not_own_parent'),
        Index(
            'idx_notes_folders_user_root',
            'user_id',
            unique=True,
            postgresql_where=(folder_type == NotesFolderType.ROOT),
        ),
        Index(
            'idx_notes_folders_user_trash',
            'user_id',
            unique=True,
            postgresql_where=(folder_type == NotesFolderType.TRASH),
        ),
    )

    def __repr__(self):
        return f"<NotesFolder(id={self.id}, name={self.name!r}, user_id={self.user_id})>"


class Note(BaseModel):
    __tablename__ = 'notes'

    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    folder_id = Column(Integer, ForeignKey('notes_folders.id'), nullable=False, index=True)

    title = Column(String(length=256), nullable=False, default='')
    body = Column(Text, nullable=False, default='')  # html
    body_plain_text = Column(Text, nullable=False, default='')

    is_pinned = Column(Boolean, nullable=False, default=False)
    pin_index = Column(Integer, nullable=True)

    # English full-text search with title matches weighted above body matches.
    search_vector = deferred(
        Column(
            TSVECTOR,
            Computed(
                "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
                "setweight(to_tsvector('english', coalesce(body_plain_text, '')), 'B')",
                persisted=True,
            ),
        )
    )

    # Relationships
    user = relationship('User', back_populates='notes')
    folder = relationship('NotesFolder', foreign_keys=[folder_id], back_populates='notes')

    __table_args__ = (
        ForeignKeyConstraint(
            ['folder_id', 'user_id'], ['notes_folders.id', 'notes_folders.user_id'],
            name='fk_notes_folder_owner',
        ),
        Index('idx_notes_search_vector', 'search_vector', postgresql_using='gin'),
        Index(
            'idx_notes_title_trgm',
            func.lower(title).label('title_lower'),
            postgresql_using='gin',
            postgresql_ops={'title_lower': 'gin_trgm_ops'},
        ),
    )

    def __repr__(self):
        return f"<Note(id={self.id}, title={self.title!r}, user_id={self.user_id})>"


class NotesAttachment(BaseModel):
    __tablename__ = 'notes_attachments'

    note_id = Column(Integer, ForeignKey('notes.id'), nullable=False, index=True)
    attachment_type = Column(String(16), nullable=False, default='image', server_default='image')
    content_type = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False, default='uploading')
    original_filename = Column(String(256), nullable=False)

    storage_key = Column(String(256), nullable=False, unique=True)
    size_bytes = Column(BigInteger, nullable=False)

    # image only fields
    preview_storage_key = Column(String(256), nullable=True)
    preview_size_bytes = Column(BigInteger, nullable=True)
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)

    __table_args__ = (
        CheckConstraint("attachment_type IN ('image', 'file')", name='ck_notes_attachments_type'),
        CheckConstraint("status IN ('uploading', 'ready')", name='ck_notes_attachments_status'),
        Index('ix_notes_attachments_cleanup', 'is_deleted', 'deleted_dt'),
    )


class NotesImport(BaseModel):
    __tablename__ = 'notes_imports'
    __table_args__ = (
        Index('ix_notes_imports_user_id_id', 'user_id', 'id'),
    )

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    filename = Column(String(256), nullable=False)
    file_count = Column(Integer, nullable=False)
    imported_count = Column(Integer, nullable=False)
    error_count = Column(Integer, nullable=False)
    errors = Column(JSONB, nullable=False)
