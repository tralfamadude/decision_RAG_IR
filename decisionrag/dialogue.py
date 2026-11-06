from dataclasses import dataclass

from .data import ConversationTurn, Query, RetrievalContext
from .retrieve import SearchPolicy, SearchResult, search
from .store import Corpus


@dataclass(frozen=True)
class DialogueQuery:
    """A retrieval input containing only the observed prefix of one dialogue."""

    dialogue_id: str
    turn_id: int
    query: Query
    history: tuple[ConversationTurn, ...]


class DialogueSession:
    """Keep retrieval-derived memory isolated by dialogue, configuration, and revision."""

    def __init__(self, dialogue_id: str, corpus_revision: str):
        self.dialogue_id = dialogue_id
        self.corpus_revision = corpus_revision
        self.recent_pages = ()

    async def retrieve(self, corpus: Corpus, example: DialogueQuery, judge, policy: SearchPolicy) -> SearchResult:
        """Commit page memory only when the entire retrieval has succeeded."""
        if example.dialogue_id != self.dialogue_id or corpus.revision != self.corpus_revision:
            raise ValueError("Dialogue session does not match the query dialogue or corpus revision")
        context = RetrievalContext(example.history, self.recent_pages if policy.multidoc2dial else ())
        result = await search(corpus, example.query, judge, policy, context=context)
        if policy.multidoc2dial and result.results:
            page_id = result.results[0].node.parent_id
            self.recent_pages = (page_id, *(page for page in self.recent_pages if page != page_id))[:2]
        return result
