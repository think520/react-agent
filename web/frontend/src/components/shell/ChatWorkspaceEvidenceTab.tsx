import { ExternalLink, FileText, Map as MapIcon } from "lucide-react";
import { NavLink } from "react-router-dom";

import { readerLocation } from "../../lib/documentLinks";
import { groupAttributionSources } from "../common";
import type { Attribution, KnowledgeContext, SourceRef } from "../../types";

export interface ChatWorkspaceEvidenceTabProps {
  sourceContext: Attribution | null;
  knowledgeContext: KnowledgeContext | null;
  onOpenSource: (source: SourceRef) => void;
  onOpenConcept: (conceptId: string) => void;
  onOpenMap: (conceptId: string) => void;
}

export function ChatWorkspaceEvidenceTab({
  sourceContext,
  knowledgeContext,
  onOpenSource,
  onOpenConcept,
  onOpenMap,
}: ChatWorkspaceEvidenceTabProps) {
  const sources = sourceContext?.sources ?? [];
  const sourceSig = sources
    .map((src) => `${src.source_id || src.document_id || src.url || ""}:${src.chunk_id || ""}`)
    .join("|");
  const sourceGroups = sources.length > 0 ? groupAttributionSources(sources) : [];
  const hasSources = sources.length > 0;
  const hasKnowledge = Boolean(
    knowledgeContext
    && ((knowledgeContext.relationships?.length ?? 0) > 0 || (knowledgeContext.concepts?.length ?? 0) > 0),
  );

  if (!hasSources && !hasKnowledge) {
    return (
      <div className="workspace-tab-pane">
        <div className="workspace-empty">
          <p>发送与资料相关的问题后，这里会集中展示本轮命中的原文片段与相关概念关系。</p>
          <p>点击任一来源即可在右侧原地对照原文，不离开对话。</p>
        </div>
      </div>
    );
  }

  return (
    <div className="workspace-tab-pane">
      <div className="workspace-scroll">
        {hasSources && (
          <section className="context-section response-sources" key={sourceSig}>
            <div className="context-heading"><FileText size={15} />本轮回答来源</div>
            <div className="context-source-list">
              {sourceGroups.map((group) => (
                <details className="context-source-group" key={group.key} open={sourceGroups.length <= 2}>
                  <summary>
                    <strong>{group.title}</strong>
                    <small>命中 {group.sources.length} 处</small>
                  </summary>
                  <div>
                    {group.sources.map((source, index) => {
                      const fullPath = readerLocation(source);
                      return (
                        <section key={source.source_id || index}>
                          <small>
                            {source.heading || (source.page ? `第 ${source.page} 页` : source.slide ? `第 ${source.slide} 页` : "原文片段")}
                          </small>
                          {source.excerpt && <p>{source.excerpt}</p>}
                          <div className="workspace-source-actions">
                            {source.document_id && (
                              <button
                                type="button"
                                className="text-link"
                                onClick={() => onOpenSource(source)}
                              >
                                同屏对照原文
                              </button>
                            )}
                            {fullPath && (
                              <NavLink className="workspace-source-ext" to={fullPath} title="全屏打开阅读器">
                                <ExternalLink size={12} />
                              </NavLink>
                            )}
                          </div>
                        </section>
                      );
                    })}
                  </div>
                </details>
              ))}
            </div>
          </section>
        )}

        {hasKnowledge && knowledgeContext && (
          <section className="context-section related-knowledge">
            <div className="context-heading"><MapIcon size={15} />相关概念关系</div>
            <div className="context-relation-list">
              {(knowledgeContext.relationships || []).slice(0, 8).map((relation) => (
                <div className="context-relation" key={relation.rel_id}>
                  <button type="button" onClick={() => onOpenConcept(relation.from_id)}>{relation.from_name}</button>
                  <span>{relation.rel_type}</span>
                  <button type="button" onClick={() => onOpenConcept(relation.to_id)}>{relation.to_name}</button>
                  {relation.evidence_status !== "valid" && (
                    <small>{relation.evidence_status === "stale" ? "来源已变化" : "暂无原文证据"}</small>
                  )}
                </div>
              ))}
              {!(knowledgeContext.relationships || []).length && knowledgeContext.concepts.slice(0, 8).map((concept) => (
                <button
                  className="context-concept"
                  type="button"
                  key={concept.concept_id}
                  onClick={() => onOpenConcept(concept.concept_id)}
                >
                  {concept.name}
                </button>
              ))}
            </div>
            {knowledgeContext.concepts[0] && (
              <button
                className="text-link"
                type="button"
                onClick={() => onOpenMap(knowledgeContext.root?.concept_id || knowledgeContext.concepts[0].concept_id)}
              >
                在知识地图查看
              </button>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
